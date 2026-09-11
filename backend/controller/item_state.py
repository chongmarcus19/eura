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
    #: T2 — HOW SURE ARE WE HE HAS THIS? Not the same question as `raised_by`, and
    #: conflating the two is a defect in its own right (see `speech_tier`).
    #: `None` means unmeasured, which is different from "measured and low".
    confidence: float | None = None
    #: The brand the user named, when the closet knows one. Carried so state does not
    #: lose what the wardrobe row already holds — an A.P.C. pair and a Levi's pair
    #: both key `::jeans`, and brand is what tells them apart for this user.
    brand: str | None = None
    #: WHERE THE CLOSET LEARNED IT — `bought` | `seen` | `heard`, or None for a row that
    #: did not come from the closet at all. `seed_from_wardrobe` read `confidence` and
    #: `brand` off the wardrobe row and dropped this one on the floor (fixed 2026-08-26),
    #: which left `speech_tier` and the prompt's own wardrobe block reading two different
    #: things about the same garment on the same turn. See `wardrobe_speech_tier`.
    source: str | None = None

    # --- T1 PREDICATION AXES (2026-08-25) -------------------------------------
    #
    # WHY THESE ARE FIELDS AND NOT VALUES OF `stance`. Seven distinct things can be
    # true of a garment and this model had two axes to hold them, so every fact
    # landed on the nearest axis that existed. Measured, both paths:
    #
    #   "make sure the overshirt isn't too boxy"   -> stance REJECTED
    #   "i don't own a stone knit, so i'll go
    #    with the cream knit"                      -> cream knit ownership NOT_OWNED
    #
    # The first is a CONSTRAINT on a garment he wants. The second is a negation whose
    # scope leaked across a resultative. Neither is a rejection and neither is an
    # absence, and the reason they were recorded as one is that there was no field for
    # what they actually are.
    #
    # THE LINE BETWEEN DURABLE AND SESSION, because it decides what may be written to
    # memory at session end. A fact about the GARMENT is durable; a fact about THIS
    # OCCASION is not. `stance`/`rejection_scope` stay session-scoped — that is
    # CLAUDE.md's never-infer-preferences-from-occasion-requests rule — and
    # `general_dislike` is the durable half of the same split. Keeping them as two
    # fields rather than one stance with a scope flag is what makes the split
    # enforceable rather than conventional.

    #: An attribute of the fit he has flagged — "boxy", "tight", "long". He still
    #: WANTS the garment; this is how he wants it worn. DURABLE: a stylist who asks
    #: twice whether the overshirt is boxy on him is not one.
    fit_concern: str | None = None
    #: The garment is worn out, stained, scuffed. Distinct from not owning it and from
    #: declining it — a condition issue is a reason to replace, not to forget. DURABLE.
    condition_issue: str | None = None
    #: He wants a NEW ONE OF THIS. Implies he still has the old one, which is what
    #: separates it from `not_owned`. DURABLE.
    wants_replacement: bool = False
    #: He wants a DIFFERENT KIND of this — a bolder graphic, a slimmer cut, another
    #: colour. The string holds the attributes he named. DURABLE, and the field J1
    #: reads to tell a variant purchase from a duplicate one.
    wants_variant: str | None = None
    #: A durable preference against the garment or its category — "I don't wear
    #: loafers". Distinct from `stance == REJECTED`, which is about tonight. DURABLE.
    general_dislike: bool = False
    #: W2 — THIS ROW IS A COLOUR OR MATERIAL FAMILY, NOT A GARMENT. "I don't wear olive or
    #: earth tones" states a durable constraint that belongs to no single garment, and the
    #: model had nowhere to put it: guard 2 drops any row whose name carries no garment noun,
    #: so the correction vanished between the utterance and the state. Two turns later she
    #: recommended rust, camel and olive.
    #:
    #: A family row is inert everywhere except `dislikes`. It is not owned, not missing, not
    #: rejected and not unengaged -- `state_summary` skips it for every other bucket, because
    #: "olive" appearing in a recap of what he owns would be worse than the bug it fixes.
    is_family: bool = False
    #: He is open to buying in this category this session. SESSION-scoped: wanting to
    #: shop tonight is not a standing fact about him.
    shopping_interest: bool = False

    @property
    def needs_purchase(self) -> bool:
        """He wants it and doesn't have it. The ONLY state that justifies shopping."""
        return self.ownership == NOT_OWNED and self.stance == ACCEPTED

    @property
    def speech_tier(self) -> str:
        """How assertively she may speak this row: `natural` | `hedged` | `silent`.

        T2. PROVENANCE IS NOT CONFIDENCE, and the first draft of this got it wrong in
        a way that would have flattened the best behaviour in the batch. Keying the
        tier on `raised_by == "closet"` hedges EVERY seeded row, and in the harness
        every seeded row is closet-provenance — so run 6a01fc62's opening turn
        ("Grey hoodie and burgundy pants actually work here… throw on the denim
        jacket", proactive 0.60, uptake 1.00) becomes "if you've still got the grey
        hoodie, if you've still got the burgundy pants". A hedge cascade replacing
        the relationship loop, and it would have PASSED the gate, because "zero
        unhedged assertions below the floor" is satisfied by hedging everything.

        So the tier reads the CONFIDENCE the closet already carries — bought 0.95,
        seen 0.85+, heard 0.6–0.8, decayed by recency — exactly as product doctrine
        states it. A seeded closet row is ground truth and sits near the bought tier.

        Provenance still does one job, and it is the right one: a row EURA proposed
        is never spoken as owned, however confident she feels about it. That is a
        claim about who said it, which is what provenance actually knows.
        """
        if self.ownership != OWNED:
            return "silent"
        if self.raised_by == "eura":
            return "silent"
        if self.raised_by == "user":
            # He said it this session. Nothing outranks that.
            return "natural"
        # The closet half of the rule lives in `wardrobe_speech_tier` because the prompt's own
        # wardrobe block has to answer the same question about the same garment, and the two
        # used to disagree.
        return wardrobe_speech_tier(self.source, self.confidence)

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
            "confidence": self.confidence,
            "brand": self.brand,
            "source": self.source,
            "speech_tier": self.speech_tier,
            # T1 — rendered even when empty. A projection that omits an axis is a
            # projection in which that axis does not exist, which is the defect this
            # round is named after.
            "fit_concern": self.fit_concern,
            "condition_issue": self.condition_issue,
            "wants_replacement": self.wants_replacement,
            "wants_variant": self.wants_variant,
            "general_dislike": self.general_dislike,
            "is_family": self.is_family,
            "shopping_interest": self.shopping_interest,
        }


#: The two thresholds the phrasing tiers turn on, named rather than inlined so the
#: doctrine and the code can be compared. From CLAUDE.md's confidence tiers:
#: seen-clearly 0.85+ is referenced naturally; heard-recent 0.6–0.8 is hedged;
#: heard-stale 0.3–0.5 is not raised proactively at all.
HEDGE_ABOVE = 0.85
SILENT_ABOVE = 0.55

#: P1-2 (CD live pass 1). THE SEEDED CLOSET IS GROUND TRUTH AND ASSERTS.
#:
#: The confidence field was wired — which was the ask — and then the seeded closet
#: defaulted into the hedge band, which is the failure the blocker existed to
#: prevent. Every seeded row came back 0.6 / hedged, the bottom of the heard-recent
#: band, because the harness writes declared `owns` with source='heard' and
#: HEARD_DEFAULT is 0.6.
#:
#: A row in `closet_items` with lifecycle_state ACTIVE is the system's own persisted
#: record. It survived a session. That is a stronger claim than "he mentioned it
#: once in conversation", which is what the heard anchor is for, and the two should
#: not share a tier.
#:
#: THE STALE ESCAPE IS DELIBERATE. Flooring unconditionally would make a genuinely
#: decayed item assert, and doctrine is explicit that heard-stale (0.3-0.5) is not
#: raised proactively. So a row whose confidence has decayed BELOW the stale line
#: keeps its own value; only the default anchor is lifted.
CLOSET_FLOOR = 0.9
STALE_BELOW = 0.5


def closet_confidence(confidence: float | None) -> float | None:
    """A CLOSET row's confidence, floored. The INPUT half of the one-rule fix.

    Unifying `wardrobe_speech_tier` was not enough, and self-review caught why: the two readers
    shared the rule and did not share its input. `seed_from_wardrobe` applied `CLOSET_FLOOR`
    before asking, and `_format_wardrobe_for_prompt` asked with the row's raw value — so a
    fresh heard row got `natural` from the projection and "hedge — 'I think you have...'" from
    the prompt block. The same contradiction the unification was meant to end, one layer down,
    on the commonest case there is: `HEARD_DEFAULT` is 0.6, so that is EVERY declared row.

    SCOPED TO CLOSET ROWS, deliberately. The floor is P1-2's rule about rows that PERSISTED —
    it is not a statement about confidence in general, and pushing it into `speech_tier`
    itself would make a directly-constructed 0.6 row assert too, which is a different and
    larger change than the defect calls for. Four tests said so when I tried it.
    """
    if not isinstance(confidence, (int, float)) or isinstance(confidence, bool):
        return CLOSET_FLOOR
    if STALE_BELOW <= confidence < CLOSET_FLOOR:
        return CLOSET_FLOOR
    return confidence


def wardrobe_speech_tier(source: str | None, confidence: float | None) -> str:
    """How assertively a CLOSET row may be spoken: `natural` | `hedged` | `silent`.

    ONE RULE, TWO READERS. `ItemState.speech_tier` and
    `prompts.eura_coaching_system._format_wardrobe_for_prompt` both answer this question about
    the same garment on the same turn, and until 2026-08-26 they answered it differently: the
    prompt's wardrobe block buckets on raw `source`, so a `heard` row renders under "Mentioned
    in conversation (hedge — 'I think you have...')", while `seed_from_wardrobe` floored the
    same row's confidence to `CLOSET_FLOOR` and `speech_tier` read that as assert-plainly.

    That is not a tuning disagreement, it is two contradictory instructions in one prompt, and
    the model resolves it by picking one — in the directness re-baseline it picked assert, and
    said "You've got the white oxford, the navy polo, brown loafers" about seeded rows.

    THE RULE IS P1-2's, UNCHANGED, and that is deliberate rather than incidental. A row that
    persisted into `closet_items` as ACTIVE survived a session; that is a stronger claim than
    "he mentioned it once", which is what the heard anchor is for. Keying the tier on
    provenance alone hedges every seeded row and produces the hedge cascade P1-2 was arbitrated
    to prevent — and board 13 is explicit that Goal 2 must not become a softening pass.

    So the floor stands and the PROMPT moves to agree with it. What still hedges is a row whose
    confidence has genuinely DECAYED below the stale line, which is the tier CLAUDE.md defines
    as "not proactively referenced, but available for matching".

    NAMED FOR CD: this resolves the contradiction in the direction of asserting. The opposite
    resolution — hedge everything the closet only ever heard about — is defensible on doctrine
    and is a product call rather than an engineering one, and it would move directness. Flagged
    rather than taken.
    """
    # COERCED, NOT ASSUMED. Both readers hand this whatever their source held: the prompt
    # formatter passes `entry.get("confidence")` straight off a wardrobe row, and
    # `states_from_snapshot` passes `row.get("confidence")` straight off a replay fixture —
    # neither coerces, and only `seed_from_wardrobe` does. A string in that field used to raise
    # a TypeError inside a @property that `to_dict`, `state_summary` and the prompt block all
    # read, so one bad row took out the whole projection and the controller turned it into a
    # generic api_error. Pre-existing in both readers; centralising the rule is what made it
    # fixable in one place, so it is fixed here rather than noted.
    if not isinstance(confidence, (int, float)) or isinstance(confidence, bool):
        return "natural"
    if confidence >= HEDGE_ABOVE:
        return "natural"
    if confidence >= SILENT_ABOVE:
        return "hedged"
    return "silent"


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

#: CONTRAST and RESULT. `and` is deliberately absent — see the module docstring.
#:
#: T1 (2026-08-25) — A CUE'S SCOPE ENDS AT A NEW PREDICATION, NOT ONLY AT A CONTRAST.
#:
#: Contrastives were the only boundary, so a resultative kept the whole utterance in
#: one clause and `_nearest_cue` handed its opening cue to every garment downstream.
#: Three separate leaks, all measured, all this one omission:
#:
#:   "i don't own a stone knit, so i'll go with the cream knit"
#:       -> cream knit NOT_OWNED. The negation's scope crossed the result.
#:   "i don't own a stone knit, so i'll go with cream"
#:       -> stone knit ACCEPTED. The commitment's scope crossed it backwards.
#:   "i donated the desert boots, so i will wear the loafers"
#:       -> loafers NOT_OWNED, via `divested_here`, which imports this regex. Durable
#:          archiving reads that, so a garment he said he would WEAR was on its way to
#:          being deleted from his closet.
#:
#: TWO SHAPES, EACH NARROWED SO IT CANNOT EAT ORDINARY ENGLISH.
#:
#: `so` — resultative only. The intensifier ("it's so baggy", "so tight") is followed
#: by an adjective; the resultative is followed by a subject. So the split requires a
#: subject-shaped word after it. Written from the class, not from the one transcript
#: line that produced it, because a bare `\bso\b` splits "the jeans are so tight" and
#: loses the adjective the phrase walk needs.
#:
#: `, <pronoun>` — a comma introducing a new finite clause. "i don't own a stone knit,
#: i'll go with cream" is the same defect with the conjunction dropped, which is how
#: people speak at least as often. Requires a PRONOUN subject: a comma before a noun
#: phrase is usually a list ("the jeans, the tee and the boots") and splitting there
#: would break the conjunctive scope this module exists to preserve.
_CLAUSE_SPLIT_RE = re.compile(
    r"(?:[.;!?]+\s+)"
    r"|(?:,?\s*\b(?:but|though|although|however|except|whereas)\b\s*)"
    r"|(?:,?\s*\bso\b\s+(?=(?:i|we|you|he|she|they|it|that|there|the|my|now|maybe|let'?s)\b))"
    r"|(?:,\s*(?=(?:i|we|you|he|she|they|it)\b|(?:i|we|you|he|she|they|it)'))",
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
#: How people say a garment is GONE. Shared with `item_extractor`, which needs the
#: same list to stop a model `not_owned` overturning the seeded closet without
#: evidence — one vocabulary, two questions.
_DIVESTMENT_ALT = (
    r"got\s+rid\s+of"
    # Allows the garment to sit between the verb and the particle, which is where
    # English usually puts it: "gave the grey trousers away", "threw those boots out".
    r"|gave\s+(?:\w+\s+){0,4}away"
    r"|threw\s+(?:\w+\s+){0,4}out"
    # CD's probe: "donated it to goodwill", "took it to the thrift store", "gave it
    # to my brother", "sold it on grailed". People name where it went, and the
    # destination is the most definitive form of the claim, not a weaker one.
    r"|donated\b"
    r"|took\s+(?:it|them|those|the\s+\w+(?:\s+\w+){0,2})\s+to\s+(?:goodwill|the\s+\w+|a\s+\w+)"
    r"|dropped\s+(?:it|them|those)\s+(?:off\s+)?at\b"
    r"|gave\s+(?:it|them|those|the\s+\w+(?:\s+\w+){0,2})\s+to\s+(?:my|his|her|their|the|a)\b"
    r"|listed\s+(?:it|them)\s+on\b"
    # `sold` and `lost` need an OBJECT and must not be followed by "on": "I'm sold on
    # the navy" is agreement, and a bare `sold\s+` matched it. `lost the plot` is
    # excluded the same way — by requiring a pronoun or an article, not by listing
    # idioms, because a list of idioms is a list that will always be incomplete.
    r"|sold\s+(?!on\b)(?:it|them|those|the|my|his|her)\b"
    # `lost` takes a PRONOUN only. "i lost the plot" is an idiom and "lost the ..."
    # is too generous a frame for a cue that flips ownership permanently; the cost is
    # that "i lost the trousers" is a miss, which is the safe direction.
    r"|lost\s+(?:it|them|those)\b"
    # The garment is usually NAMED here, not pronominalised: "i don't have the
    # chinos anymore". Requiring a pronoun made this a miss on the commonest phrasing.
    r"|(?:don'?t|do\s+not)\s+have\s+(?:\w+\s+){0,3}any\s?more"
    r"|doesn'?t\s+fit\s+any\s?more"
    r"|not\s+mine\s+any\s?more"
)

#: A divestment he CONSIDERED and did not do. "i nearly gave that chore coat away
#: last month but i kept it" is the opposite of a divestment, and this cue flips
#: ownership PERMANENTLY once durable archiving is wired to it.
#:
#: Not hypothetical and not caught by the original false-positive set: that set tested
#: unrelated idioms ("she gave me a good tip", "i lost the plot") and never tested a
#: near-miss of the real thing. "i nearly donated it" matched.
_NEAR_MISS_RE = re.compile(
    r"\b(?:nearly|almost|very\s+nearly|this\s+close\s+to)\b"
    r"|\b(?:was|were)\s+(?:going\s+to|gonna|about\s+to)\b"
    r"|\bthought\s+about\b"
    r"|\bconsidered\b"
    r"|\bmeant\s+to\b"
    r"|\balmost\s+did\b",
    re.I,
)


def divested_here(text: str, garment: str) -> bool:
    """Is THIS garment being described as gone, in the clause that mentions it?

    ONE FUNCTION, THREE CALL SITES — `item_extractor.merge`, the heard-item writer,
    and anything that follows. CD's final probe found the seam between two copies of
    this question, and it is the third time in this round that a duplicated rule
    drifted (after `folding_keys` and the divestment vocabulary itself). The lesson
    keeps arriving in the same shape, so this one lives at the bottom.

    THE DEFECT IT CLOSES, and it is the most serious of the round:

        "i donated the desert boots to goodwill last month, but i am definitely
         keeping the chore coat"

    `merge` asked `is_divestment(utterance)` — the WHOLE sentence — so the cue
    applied to every garment the sentence named. The chore coat was recorded
    not_owned by the clause in which he said he was keeping it. Durable archiving
    reads that state, so the garment would have been permanently removed from his
    closet BY AN AFFIRMATIVE STATEMENT. Reversal cannot rescue it: the reversal
    utterance and the deletion utterance are the same words.

    CONTRASTIVE SPLIT ONLY — `_CLAUSE_SPLIT_RE`, which breaks on but/though/however
    and sentence ends, NOT on "and". Polarity FLIPS across a contrastive conjunction
    and CARRIES across a conjunctive one: "i sold the vest and the parka" divests
    both, and an "and"-splitting version leaked the parka. Both scopes were wrong in
    opposite directions before this — one over-applied, one under-applied.
    """
    try:
        target = _phrase_key(garment or "")
        if not target:
            return False
        for clause in _CLAUSE_SPLIT_RE.split(text or ""):
            if not is_divestment(clause):
                continue
            if any(_phrase_key(p) == target for p, _ in extract_item_phrases(clause)):
                return True
    except Exception:
        return False
    return False


#: "i don't have a GOOD white oxford" is about quality, not existence: he has one and wants a
#: better one. See `denied_here(closet=True)`.
_QUALIFIED_ABSENCE_RE = re.compile(
    r"\b(?:(?:don'?t|do\s+not)\s+(?:actually\s+)?(?:own|have)|haven'?t\s+got)\s+(?:a|an|any)\s+"
    r"(?:good|decent|proper|nice|nicer|real|great|solid|quality|better|new|smart|dressy|dressier|clean|fresh)\b",
    re.I,
)


def denied_here(text: str, garment: str, *, closet: bool = False) -> bool:
    """Did he explicitly say he does NOT have THIS garment, in the clause naming it?

    `closet=True` is the narrower question asked before a denial may OVERTURN THE SEEDED CLOSET
    (Round 2 L10, found on the real extractor path): "i don't have a good white oxford, find me
    one" read as a denial, the closet's owned row went `not_owned`, and session end archived the
    shirt he owns. A quality gap ("a good one") and a bare stated need ("i need to buy a white
    oxford") are not claims that the garment is not there, so they do not count. The heard writer
    keeps the broad question: over-denying is the safe direction there, keeping the row is the
    safe direction here.

    T2 (2026-08-25) — THE CORRECTION THAT ADAPTED HER SPEECH AND NOT HER STATE.

    `item_extractor._apply_ownership` refuses a model `not_owned` against a
    CLOSET-seeded `owned` unless there is divestment evidence. That guard is right for
    a passing mention — the seeded closet is ground truth and one utterance read by one
    model call is not — and it has no exception for the case it most needs one:

        USER: i don't own a white oxford — i've got a navy one
        EURA: (adapts correctly, in speech)
        STATE: white oxford shirt, still owned. Referenced again next session.

    Correcting her is the single most direct thing a user can do about his own closet,
    and it was the one thing that could not land. Divestment ("I gave it away") is a
    DIFFERENT claim — the garment existed and is gone — and the vocabulary for it does
    not cover a plain denial that it was ever there.

    ONE FUNCTION, THE SAME SHAPE AS `divested_here`, deliberately: same clause split,
    same phrase-key comparison, same never-raises contract. Two questions, two
    vocabularies, one implementation of "does this cue apply to THIS garment" — because
    three defects last round came from one question answered in two places.
    """
    try:
        target = _phrase_key(garment or "")
        if not target:
            return False
        for clause in _CLAUSE_SPLIT_RE.split(text or ""):
            if not _NOT_OWN_CUE_RE.search(clause or ""):
                continue
            if closet and (
                _QUALIFIED_ABSENCE_RE.search(clause)
                or (_SHOPPING_FRAME_RE.search(clause) and not _DENIAL_CUE_RE.search(clause))
            ):
                continue
            if any(_phrase_key(p) == target for p, _ in extract_item_phrases(clause)):
                return True
    except Exception:
        return False
    return False


def is_divestment(text: str) -> bool:
    """Did he say the garment is GONE — as opposed to nearly gone, or coming back?

    The near-miss check is scoped to the CLAUSE holding the cue, not the whole
    utterance, so "i donated the coat. i nearly kept it" still divests.
    """
    if not isinstance(text, str) or not text:
        return False
    match = _DIVESTMENT_RE.search(text)
    if not match:
        return False
    start = max((text.rfind(c, 0, match.start()) for c in (".", "!", "?", ";", ",")), default=-1)
    return not _NEAR_MISS_RE.search(text[max(start, 0) : match.end()])


_DIVESTMENT_RE = re.compile(_DIVESTMENT_ALT, re.I)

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
    r"|nothing\s+like\s+that"
    # THE `never` FAMILY, AND IT IS THE ONE THAT CORRECTS HER (board #157, wave run
    # `correction_ownership` warm-aeaf2ad8). The cue set covered "I don't own it" and had no
    # form of "I never owned it" at all, so:
    #
    #     USER:  i never said i owned chelsea boots
    #     EURA:  You're right, my bad.            <- adapts in speech
    #     STATE: ... chore jacket, CHELSEA BOOTS  <- the denial ADDED the garment
    #
    # "I never said I owned X" is a correction of HER, which is the most direct thing a user
    # can do about his own closet, and it read as an ownership mention because the clause
    # literally contains the words `owned chelsea boots`.
    r"|i\s+never\s+said\s+i\s+(?:owned|had|have|own)"
    r"|never\s+said\s+i\s+(?:owned|had|have|own)"
    r"|i\s+never\s+(?:owned|had)\b"
    # DIVESTMENT IS NOT-OWNING (CD live pass 1, P1-1). "i gave the grey trousers
    # away when i moved" left the row `owned` and the model read it as a REJECTION
    # — a stance, which is occasion-scoped and expires. Not-owning is permanent, and
    # the difference decides whether the piece is eligible again next session.
    # `got rid of` was already here; the rest of the ways people say it were not.
    r"|" + _DIVESTMENT_ALT + r")",
    re.I,
)

#: T1 — HOW A GARMENT FITS, WHICH IS NOT WHETHER HE WANTS IT.
#:
#: `_REJECT_CUE_RE` carries `too (casual|formal|much|dressy|loud|flashy|tight|baggy)`
#: with NO polarity check, so a CONSTRAINT read as a refusal:
#:
#:     "make sure the overshirt isn't too boxy"   ->  overshirt REJECTED
#:
#: He wants the overshirt. He is telling us how to use it. Recording that as a
#: rejection drops it out of his own recap, and nothing later puts it back.
#:
#: POLARITY IS THE DISCRIMINATOR, and it cuts cleanly both ways:
#:   "that blazer's too tight"                 -> a fit concern AND a rejection
#:   "make sure the blazer isn't too tight"    -> a fit concern and NOTHING ELSE
#: So a negated `too X` is masked out of the reject scan and recorded on its own axis;
#: a bare `too X` keeps today's behaviour and gains the attribute alongside it.
_FIT_ATTR = (
    r"boxy|baggy|tight|loose|short|long|slim|wide|big|small|snug|roomy|cropped|oversized|"
    r"casual|formal|dressy|loud|flashy|much|stiff|shiny|bright"
)

#: A negated fit constraint. The negator has to sit in front of the attribute, within a
#: short window, so "not the boxy one, the slim one" (a choice between two garments) is
#: not read as a constraint on one.
_NEGATED_FIT_RE = re.compile(
    r"\b(?:not|isn'?t|aren'?t|is\s+not|are\s+not|don'?t|doesn'?t|won'?t|wouldn'?t|nothing)\s+"
    r"(?:\w+\s+){0,2}?(?:too\s+)?(?:" + _FIT_ATTR + r")\b",
    re.I,
)

#: A plain fit observation, negated or not. Used only to NAME the attribute once one of
#: the two frames above has decided the clause is about fit.
_FIT_ATTR_RE = re.compile(r"\b(?:" + _FIT_ATTR + r")\b", re.I)

#: A bare `too X`. Kept separate from the reject list so the attribute can be recorded
#: even on the turns where the rejection is also correct.
_BARE_FIT_RE = re.compile(r"\btoo\s+(?:" + _FIT_ATTR + r")\b", re.I)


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
    # S1 DEFECT 3 — A HEDGED PURCHASE DECLINE (2026-08-25).
    #
    # `to buy leather jacket` was set at T2, the user said "i'm not sure i want to buy
    # one just for this" at T3, she swapped to the bomber — and the leather jacket was
    # STILL on the shopping list at T6, through lock-in.
    #
    # NOT A `needs_purchase` WRITE, which is what the spec asked for. `needs_purchase`
    # is DERIVED — `not_owned AND stance == ACCEPTED` — so nothing sets it and nothing
    # can clear it. The row was still ACCEPTED because none of the cues above is a word
    # for a soft no. "don't want" is here; "not sure I want" was not, and that is how
    # people actually decline something they were half-sold on.
    #
    # FALSE POSITIVES ARE THE EXPENSIVE DIRECTION and each of these is scoped to a
    # PURCHASE verb for that reason. "not sure which one" and "not sure about the
    # colour" are a question and a doubt, not declines, and both must stay silent —
    # asserted in test_item_state.
    r"|not\s+sure\s+i\s+(?:want|need)\b[^.!?]{0,24}\b(?:buy|buying|get|getting|spend|spending)\b"
    r"|(?:don'?t|do\s+not)\s+think\s+i\s+(?:want|need)\s+to\s+(?:buy|get|spend)\b"
    r"|not\s+(?:looking|planning|going|gonna)\s+to?\s*(?:buy|get|spend)\b"
    r"|i'?m\s+not\s+buying\b"
    r"|(?:don'?t|do\s+not)\s+want\s+to\s+(?:buy|spend)\b"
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

#: An utterance that OPENS as a question. English marks this at the front, and voice
#: users do not punctuate — so a clause starting "what would i need to buy" is a
#: question whatever it ends with.
#:
#: Anchored at the start and nowhere else. "the jeans, what about them" is a question;
#: "i don't own a stone knit, so what" is not the shape this is for, and a
#: search-anywhere version would silence real ownership statements that merely contain
#: an interrogative word.
_INTERROGATIVE_LEAD_RE = re.compile(
    r"^\W*(?:what|which|how|where|when|why|who|do|does|did|can|could|should|would|is|are|any)\b",
    re.I,
)

#: THE SAME WORDS, ANYWHERE IN THE CLAUSE. Anchoring to the clause start was not enough
#: and CD's live probe is why:
#:
#:     "you tell me, what do i already have that works with it"
#:
#: The clause opens on "you", so `_INTERROGATIVE_LEAD_RE` did not match; `already have`
#: then matched as an OWN cue, the pronoun in "it" resolved it against what SHE had
#: proposed, and a fitted tee the user had never mentioned came back OWNED — with the
#: question recorded as its own evidence.
#:
#: That is the mirror of the buy-question inversion: an interrogative ABOUT ownership
#: read as an assertion OF ownership. Asking what he already has is the opposite of
#: telling us.
#:
#: NOT used to suppress cues wholesale — see `observe_user_turn`. A question that also
#: NAMES a garment ("i've got a blazer, does it work?") is still an ownership statement,
#: and killing every cue in an interrogative clause would lose it. This gates only the
#: bare-cue path, where there is no named garment and the referent is HER proposal.
_INTERROGATIVE_ANYWHERE_RE = re.compile(
    r"\b(?:what|which|how|where|when|why|who)\b"
    r"|\b(?:do|does|did|can|could|should|would|is|are)\s+(?:i|we|you|he|she|they|it)\b",
    re.I,
)

#: SHOPPING FRAMES ARE NOT DENIALS, and bundling them was the second half of the same
#: defect. `_NOT_OWN_CUE_RE` carries "i'd need to buy" alongside "i don't own", on the
#: reasoning that both state absence — true when the speaker names the garment, and
#: false when the frame is a QUESTION resolved against what SHE just proposed:
#:
#:     EURA: navy blazer, grey trousers, brown loafers  (proposed, and he owns them)
#:     USER: what would i need to buy to round that out
#:     ->    all three marked not_owned, via the bare-cue referent path
#:
#: He asked what to buy. He said nothing about owning anything. So a bare cue whose only
#: source is a shopping frame may not write ownership onto rows SHE put on the table —
#: the same asymmetry the bare REJECT already has, and for the same reason: the false
#: direction is durable and nothing later undoes it.
#:
#: A genuine denial resolved against her proposal still lands. "I don't own any of that"
#: is a claim about his closet and is not in this set.
#: The half of `_NOT_OWN_CUE_RE` that IS a claim about his closet. Named so a shopping
#: frame and a denial in the same clause ("i don't own a belt, i'd need to buy one")
#: resolves as the denial it is.
_DENIAL_CUE_RE = re.compile(
    r"\b(?:i\s+don'?t\s+(?:own|have)|i\s+do\s+not\s+(?:own|have)|don'?t\s+own"
    r"|i\s+haven'?t\s+got|no\s+(?:longer|more)\s+(?:own|have)|nothing\s+like\s+that)\b",
    re.I,
)

_SHOPPING_FRAME_RE = re.compile(
    r"\b(?:i'?d\s+need\s+to\s+(?:buy|get|pick\s+up)"
    r"|i\s+need\s+to\s+(?:buy|get|pick\s+up)"
    r"|i\s+would\s+need\s+to\s+(?:buy|get))\b",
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
    r"|at\s+the\s+top|from\s+the\s+top|top\s+of\s+the"
    # P2-2 (CD live pass 1). "that's your top half sorted" put a garment named
    # `top` into state, raised_by eura. `top` IS a garment noun ("a navy top"), so
    # the fix is not to remove it — it is that these frames are POSITIONAL. Same
    # class as `denim one`: a fragment is not a garment. Harm is low (silent tier)
    # but it pollutes eura_proposed_last_turn and any proposed-items metric.
    r"|top\s+half|up\s+top|on\s+top|bottom\s+half"
    # `SUIT` AS A VERB (2026-08-25, found on a live `contrastive_so` run). She said
    # "Either works with cream, and both suit a birthday dinner" and a garment called
    # `suit` entered state, ACCEPTED, and reached the recap of a conversation about a
    # knit and some trousers.
    #
    # The existing entry covers `suits you` / `suits me` — the reflexive frame someone
    # had already seen fail. The verb takes an ordinary object just as often ("both suit
    # the room", "it suits the occasion"), and a list of observed frames is a list that
    # will always be incomplete, so this is the frame rather than the instances: `suit`
    # or `suits` followed by a determiner, with no determiner or modifier in FRONT of it.
    # "a charcoal suit and a white shirt" is untouched — the article makes it a noun.
    r"|(?<!\ba\s)(?<!\ban\s)(?<!\bthe\s)(?<!\bmy\s)(?<!\byour\s)"
    r"\bsuits?\s+(?:a|an|the|any|this|that|these|those|his|her|your|their|my)\b)\b",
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


#: A trailing possessive clitic on the head noun. See `_norm_token`.
_POSSESSIVE_CLITIC_RE = re.compile(r"(?:'|\u2019)s$")


def _norm_token(tok: str) -> str:
    """Fold a token to its garment or accessory base form, or '' if it is neither.

    T1 — THE POSSESSIVE CLITIC. `_TOKEN_RE` keeps the apostrophe, so "blazer's" arrives
    as one token and matched nothing: "that blazer's too tight" extracted NO GARMENT
    and recorded nothing at all, while "that blazer is too tight" recorded it fine.
    A contraction is the commonest way people say this, so the fit axis was
    unreachable on the phrasing that most needs it.

    Stripping the clitic before the plural fold is safe because the result still has to
    BE a garment noun: "it's" folds to "it" and matches nothing, "that's" to "that" and
    matches nothing. Only a real garment survives.
    """
    if tok in GARMENT_NOUNS or tok in _ACCESSORY_NOUNS:
        return tok
    if tok.endswith("'s") or tok.endswith("\u2019s"):
        tok = tok[:-2]
        if tok in GARMENT_NOUNS or tok in _ACCESSORY_NOUNS:
            return tok
    base = tok[:-1] if tok.endswith("s") else tok
    return base if base in GARMENT_NOUNS or base in _ACCESSORY_NOUNS else ""


# --- T1: CANONICAL GARMENT IDENTITY (2026-08-24) -------------------------------
#
# THE DEFECT. A seeded closet stores "white oxford shirt"; he says "white oxford".
# `canonical_garment` is head-final, so the first keys `shirt` and the second keys
# `oxford` — two rows for one garment. Then `_merge_target` cannot rescue it,
# because it folds only a COLOURLESS key and both of these carry a colour. The state
# read `owns white oxford shirt` and `lacks white oxford` simultaneously for six
# consecutive turns (run e437ac78), and `needs_purchase` is the field the recap
# renders from — she offered to help him buy a shirt hanging in his wardrobe.
#
# THIS MODULE READS `garment_vocab`, IT DOES NOT EDIT IT. `canonical_garment` /
# `_GARMENT_FAMILY` is consumed by shopify/normalize, shopify/query, mart/recommend,
# mart/harness/feed, feed_blend, brand_gate, retrieval/guard, need_generator and
# reference_card. Folding `oxford -> shirt` THERE would change Shopify category
# resolution and mart feed dedup. So the fold lives here, layered on top of what
# `canonical_garment` returns.
#
# THE COUNTERVAILING RISK, and why the key grew a third slot. Folding harder makes
# same-colour SUBTYPE pairs collide: "black chelsea boots" and "black work boots"
# already key `black:boot` on main today, as do "navy wool blazer" and "navy linen
# blazer". A conflation is WORSE than the inversion it replaces, because it produces
# no contradictory row for the invariant below to catch — it is silent. So the key is
# `colour:subtype:family`: the family folds so the two names of one garment meet, and
# the subtype survives so two different garments do not.

#: Subtype words that IMPLY a family when they stand alone. "chelseas" is a boot,
#: "an oxford" is a shirt. Resolving these is what makes the short name and the full
#: name meet in one row.
#:
#: `oxford` is deliberately mapped to `shirt`, not `shoe`, and that is a KNOWN LIMIT
#: rather than an oversight: across the 2026-08-24 batch "white oxford" is a shirt in
#: six runs and a shoe in one ("oxfords or derbies", 53b7ecf1). The loss is that
#: "white oxfords" (shoes) would share a row with "white oxford" (shirt). Mapping it
#: to `shoe` instead would break the six, so this takes the smaller error and names it.
_SUBTYPE_OF: dict[str, str] = {
    # shirts
    "oxford": "shirt",
    "henley": "shirt",
    # A STANDALONE MATERIAL WORD NEEDS A FAMILY TOO (CD final probe, fifth instance
    # of the split-entity class — this one on the PROPOSAL path). She said "cream
    # cable knit" beside the seeded "cream cable knit sweater" and minted a second
    # row, because `knit` resolved to the family `knit` and the seeded row to
    # `sweater`. Same for "the flannel" against "grey flannel shirt".
    #
    # ONLY THE UNAMBIGUOUS ONES. `denim`, `corduroy`, `cashmere`, `leather`, `suede`,
    # `linen`, `wool` and `tweed` are all left alone on purpose: "the denim" is jeans
    # or a denim jacket depending on the closet, and guessing a family for it is the
    # over-merge mistake in a new place. They stay standalone heads with their own
    # family, which is the honest answer when the word does not name a garment.
    "flannel": "shirt",
    "knit": "sweater",
    "button-up": "shirt",
    "button-down": "shirt",
    # boots
    "chelsea": "boot",
    "chukka": "boot",
    "combat": "boot",
    # outerwear (CD durable probe, third instance of the split-entity class — this
    # time on the PROPOSAL path: she said "Black bomber" and minted a second row
    # beside the seeded "black bomber jacket").
    #
    # Only the subtypes whose SHORT and COMPOUND forms are both ordinary speech —
    # "the bomber" / "bomber jacket", "the trench" / "trench coat". `parka`,
    # `anorak` and `overshirt` are deliberately absent: nobody says "parka jacket",
    # so they are already stable single-name families and folding them would be
    # over-merge with no defect behind it.
    "bomber": "jacket",
    "puffer": "jacket",
    "windbreaker": "jacket",
    "harrington": "jacket",
    "trench": "coat",
    "chore": "coat",
    # CD probe 4 — "charcoal wool topcoat" lost its head noun entirely because
    # `topcoat` is in no vocabulary this module reads, so `wool` stood as the head
    # and the garment vanished from state. A Seattle user had no overcoat.
    #
    # Audited the neighbourhood rather than adding the one word: overcoat, raincoat,
    # peacoat, cardigan, gilet, anorak and parka were all already known; these six
    # were the whole gap. Added HERE rather than to `GARMENT_NOUNS`, which feeds the
    # shop-intent classifier and the per-garment feed cap — same read-not-edit rule
    # T1 established for `garment_vocab`.
    "topcoat": "coat",
    "greatcoat": "coat",
    "trenchcoat": "coat",
    "waistcoat": "vest",
    "moccasin": "shoe",
    "espadrille": "shoe",
    # shoes — `derby`/`derbies` also closes an X6 incorrect drop: it keyed '' and the
    # grounding guard dropped a garment the user had just named.
    "derby": "shoe",
    "brogue": "shoe",
    "loafer": "shoe",
    "sneaker": "shoe",
    "trainer": "shoe",
}

#: Words that DISTINGUISH two garments of the same family without implying a family
#: of their own. A "work boot" and a "chelsea boot" are not the same boot; a wool
#: blazer and a linen blazer are not the same blazer.
#:
#: Deliberately NARROW. The pre-existing contract is that cut and wash are dropped so
#: "dark jeans" and "washed dark denim jeans" stay ONE item, and that contract is
#: still right — those name one garment described twice. Only purpose and material
#: are here, because those are what make a stylist treat two pieces as different
#: things. `dark`, `washed`, `slim`, `cropped` and the rest of _STYLE_MODIFIERS are
#: absent on purpose.
_DISTINGUISHING: frozenset[str] = frozenset(
    {
        # purpose / construction
        "work",
        "carpenter",
        "cargo",
        "chore",
        "field",
        "dress",
        "hiking",
        "service",
        # material
        "wool",
        "linen",
        "leather",
        "suede",
        "cashmere",
        "corduroy",
        "tweed",
        "merino",
        "denim",
        # CD divestment probe, the weak-key half. "waxed canvas jacket" keyed
        # `::jacket` — no colour, no subtype — so ANY second uncoloured jacket in a
        # closet collides with it. That is Blocker 2's over-merge risk arriving from
        # the opposite direction: subtype is retained on chelsea and loafer and was
        # dropped on jacket, purely because these material words were missing.
        "canvas",
        "waxed",
        "flannel",
        "twill",
        "chambray",
        "fleece",
        "nylon",
        "shearling",
        "moleskin",
        "poplin",
        "seersucker",
    }
)

#: A material that is REDUNDANT with its own family carries no information and must
#: not split a row: "denim jeans" and "jeans" are one thing, and so are "leather
#: loafers" and "loafers". Without this the `_DISTINGUISHING` materials above would
#: re-break the very equality the pre-existing contract guarantees.
_REDUNDANT_SUBTYPE: dict[str, frozenset[str]] = {
    "jeans": frozenset({"denim"}),
    "shoe": frozenset({"leather"}),
    "loafer": frozenset({"leather"}),
    "boot": frozenset({"leather"}),
    "belt": frozenset({"leather"}),
}


def _subtype_base(tok: str) -> str:
    """`tok` folded to a known subtype word, or '' if it is not one.

    Handles the two plural shapes English uses for these: `chelseas` -> `chelsea`,
    and the -ies form `derbies` -> `derby`. Without the second, `derbies` folded to
    `derbie`, which is not a word and keyed a garment nobody could match.
    """
    if tok in _SUBTYPE_OF or tok in _DISTINGUISHING:
        return tok
    if tok.endswith("ies"):
        cand = tok[:-3] + "y"
        if cand in _SUBTYPE_OF or cand in _DISTINGUISHING:
            return cand
    if tok.endswith("s"):
        cand = tok[:-1]
        if cand in _SUBTYPE_OF or cand in _DISTINGUISHING:
            return cand
    return ""


def _subtype_and_family(phrase: str) -> tuple[str, str]:
    """The (subtype, family) pair for `phrase`. Either may be ''.

    Head-final like `canonical_garment`, and for the same reason: English garment
    compounds put the head last, so the LAST subtype word wins ("wool chelsea boot"
    is a chelsea, not a wool).
    """
    family = canonical_garment(phrase) or ""
    subtype = ""
    for tok in _TOKEN_RE.findall(phrase.lower()):
        base = _subtype_base(tok)
        if base:
            subtype = base
    # A subtype standing alone IS its family: "chelseas" -> boot, "an oxford" -> shirt.
    if subtype in _SUBTYPE_OF and (not family or family == subtype):
        family = _SUBTYPE_OF[subtype]
    if subtype and family and subtype in _REDUNDANT_SUBTYPE.get(family, frozenset()):
        subtype = ""
    if subtype == family:
        subtype = ""
    return subtype, family


#: THE COLOUR SLOT'S VOCABULARY, AND WHY IT IS NOT `COLOR_MODIFIERS` (R2 defect 3).
#:
#: `_phrase_key` read its colour from `COLOR_MODIFIERS` alone — seventeen words that
#: include burgundy, camel and olive and do NOT include blue, red, green, pink, purple,
#: yellow or orange. So every primary-coloured garment keyed with an EMPTY colour slot
#: and collided with every other one of its kind:
#:
#:     T1  i have a light blue oxford        ->  :oxford:shirt
#:     T2  i don't own a pink oxford         ->  :oxford:shirt   SAME ROW
#:     final state: one row, named light blue oxford, ownership NOT_OWNED
#:
#: A garment he owns, erased by a sentence about a different garment — a full ownership
#: inversion out of two ordinary sentences, with no ellipsis and no multi-predicate
#: utterance anywhere near it. It is invisible to T1's exit criterion because no buy
#: question was asked.
#:
#: THE FIX WAS ALREADY WRITTEN DOWN, NINE HUNDRED LINES UP. See the comment on
#: `_MODIFIERS`: the two colour sets are not the same, a colour the walk does not
#: recognise truncated the phrase, and the fix was to fold both together. That landed
#: for the phrase walk. This second reader of the same vocabulary never got it — which
#: is the audit-what-it-READS class, inside the state layer rather than the gates.
_KEY_COLOURS: frozenset[str] = COLOR_MODIFIERS | frozenset(COLOR_WORDS)

#: A SHADE IS NOT A COLOUR, and `dark` sitting in `COLOR_MODIFIERS` made it one. Because
#: the scan took the FIRST match, `dark` outranked the actual colour and broke the key in
#: both directions at once:
#:
#:     dark navy blazer   ->  dark::blazer
#:     dark olive blazer  ->  dark::blazer    merged; they are different jackets
#:     navy blazer        ->  navy::blazer    split from `dark navy blazer`
#:
#: So the scan is head-final like `_subtype_and_family`, for the same reason English
#: gives it — in "dark navy" the colour is navy and dark modifies it. A shade still wins
#: when it is all he said, because "dark jeans" is a real distinction from "jeans" and
#: keying it colourless would fold them.
_SHADE_QUALIFIERS: frozenset[str] = frozenset({"dark", "light", "pale", "deep", "bright"})


def _key_colour(tokens) -> str:
    """The colour that goes in a dedup key: head-final, shade-aware, never raises."""
    colour = ""
    shade = ""
    for tok in tokens:
        if tok not in _KEY_COLOURS:
            continue
        if tok in _SHADE_QUALIFIERS:
            shade = tok
        else:
            colour = tok
    return colour or shade


def _phrase_key(phrase: str) -> str:
    """Dedup key for a garment phrase: `colour:subtype:family`.

    Coarse on purpose. "black chelseas" and "black leather chelsea boots" must
    collide (they are the same shoes) while "black chelseas" and "brown loafers"
    must not. Colour is the modifier that survives into the key because it is what
    users actually use to tell two of the same garment apart; cut and wash are
    dropped, so "dark jeans" and "washed dark denim jeans" are one item.

    T1 added the SUBTYPE slot and the family fold. See the block comment above
    `_SUBTYPE_OF`: the fold is what makes "white oxford shirt" and "white oxford"
    one row, and the subtype is what stops "black chelsea boots" and "black work
    boots" from becoming one row on the way.
    """
    subtype, family = _subtype_and_family(phrase)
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
    color = _key_colour(_TOKEN_RE.findall(phrase.lower()))
    return f"{color}:{subtype}:{family}" if family else ""


#: How far the FORWARD scan looks for a garment noun. Three covers "tan suede desert
#: boots" and "cream cable knit sweater"; unbounded would let it wander into the next
#: clause on a run-on sentence.
_HEAD_SCAN_LIMIT = 3

#: How many UNRECOGNISED tokens the backward walk will absorb as modifiers.
#:
#: Budgeted by unknown count, NOT by distance. A distance bound also rations KNOWN
#: modifiers, and "clean dark indigo denim jeans" is four of them — the first version
#: of this bound truncated it to "dark indigo denim jeans". Known modifiers are free;
#: only guessing is rationed.
_UNKNOWN_MODIFIER_BUDGET = 2

#: Tokens that END a garment phrase. Without these the scan treats "flannel AND
#: carpenter pants" as one phrase and loses the flannel — which is the same class of
#: bug in the opposite direction, and one this module has already shipped once.
_PHRASE_BREAK: frozenset[str] = frozenset(
    {"and", "or", "plus", "with", "but", "then", "over", "under", "for", "to", "in", "on"}
)


def _adjacent_to_modifier(toks, idx: int) -> bool:
    """Is the unknown token at `idx` sitting inside a run of known modifiers?

    "tan suede DESERT boots" — `desert` is unknown, and `suede` to its left is a
    known modifier, so it is part of the same noun phrase rather than the start of a
    new one.
    """
    left = toks[idx - 1][0] if idx > 0 else ""
    return bool(left) and (left in _MODIFIERS or bool(_norm_token(left)))


def wardrobe_garment(text: str) -> tuple[str, str] | None:
    """(name, key) for ONE declared wardrobe row, or None. Never raises.

    THE UNKNOWN-HEAD FALLBACK (CD probe 6), and it is why the vocabulary stops being
    a correctness dependency.

    Three of four unknown heads already degrade safely, because the phrase contains a
    known garment noun somewhere: "waxed barn jacket", "navy car coat", "olive
    quilted gilet". Only a phrase with NO known noun anywhere fails, and it fails
    UNSAFELY — "brown corduroy shacket" keyed to `corduroy`, the name truncated to
    "brown corduroy", and the garment left the closet. Same shape as the topcoat.

    So when nothing in the row is a garment word we know, the LAST token is the head.
    "brown corduroy shacket" becomes `brown::shacket`, name intact. Eura does not
    know what a shacket IS — which is fine — but she knows he has one, and it is
    coachable, matchable, divestable and archivable. Every future unknown word
    becomes a harmless opaque row instead of a silent deletion.

    SCOPED TO THE SEED PATH ON PURPOSE, and this is the guard that matters. A
    wardrobe row is a garment by construction; a sentence is not. Applied to free
    text the same rule turns "i wore the flannel yesterday" into a garment called
    `yesterday` — verified, not hypothesised — so conversation keeps the
    conservative extractor.

    The second guard is CD's: fall back only when the last token is not itself a
    known modifier or material, so "brown corduroy" still keys to `corduroy`.
    """
    if not isinstance(text, str) or not text.strip():
        return None
    try:
        phrases = extract_item_phrases(text)
        toks = _TOKEN_RE.findall(text.lower())
        last = toks[-1] if toks else ""
        known_last = bool(_norm_token(last) or last in _STANDALONE_HEADS or _subtype_base(last) in _SUBTYPE_OF)
        if not last or known_last or last in _MODIFIERS:
            # Ordinary path: something in the row is a garment word we recognise, or
            # the row ends in a modifier and has nothing to promote.
            if not phrases:
                return None
            phrase = phrases[-1][0]
            key = _phrase_key(phrase)
            return (phrase, key) if key else None

        # Same vocabulary as `_phrase_key` — this branch mints a key for a head the
        # garment vocabulary has never seen ("a blue beanie"), and reading a narrower
        # colour set here would collide those the same way.
        colour = _key_colour(toks)
        return (text.strip(), f"{colour}::{last}")
    except Exception:  # pragma: no cover - defensive; must never break a seed
        return None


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
        # X6 — A SUBTYPE THAT IMPLIES A FAMILY IS A HEAD. `derbies` and `button-up`
        # are garments; neither is in GARMENT_NOUNS, so both returned zero phrases
        # and the grounding guard dropped them as "not a garment word at all". Those
        # were reported in the 2026-08-24 batch as correct drops. They were not.
        # Only the family-implying half of the subtype vocabulary counts here:
        # `_DISTINGUISHING` words like `work` or `wool` are modifiers, not heads.
        if _subtype_base(tok) in _SUBTYPE_OF:
            return True
        if tok not in _STANDALONE_HEADS:
            return False
        nxt = idx + 1
        # T1 — ANAPHORA IS NOT A GARMENT. "the denim one" points BACK at a piece
        # already on the table; it does not name a new one. Live defect (6a01fc62):
        # the user said "i've got the denim one" about a jacket she had just
        # proposed, and state recorded `denim` as a second garment beside `denim
        # jacket`. Suppressing the head here lets the pronoun/bare-verdict fallback
        # in `observe_user_turn` resolve the referent, which is its job.
        if nxt < len(toks) and _joins(idx, nxt) and toks[nxt][0] in ("one", "ones"):
            return False
        # A MATERIAL WORD IS ONLY THE HEAD IF NO GARMENT NOUN FOLLOWS IT IN THE SAME
        # PHRASE — not merely if the NEXT token is not one (CD divestment probe,
        # finding 2). The seeded closet held ONE garment, "denim chore coat", and
        # produced TWO rows: `denim` and `denim chore coat`, both owned, both 0.9,
        # both spoken as owned. `chore` is a style modifier rather than a garment
        # noun, so the old one-token lookahead let `denim` stand as a head.
        #
        # This is T1's own acceptance criterion — zero split entities — failing on
        # the SEED path. Pass 1 missed it because none of that fixture's six garments
        # had a material word ahead of a two-word head noun.
        #
        # Scan forward over the adjacent modifier run instead: if any garment noun is
        # reachable without crossing punctuation, the material is a modifier of it.
        # SCAN TO THE LAST GARMENT NOUN, TREATING UNKNOWN TOKENS AS MODIFIERS.
        #
        # The previous version broke on any token outside `_MODIFIERS`, which made an
        # unrecognised adjective a TERMINATOR rather than a modifier. On realistic
        # three-word names that lost garments outright (CD probe 4):
        #   "tan suede desert boots"    -> "tan suede" + "boots"   (desert stopped it)
        #   "charcoal wool topcoat"     -> "charcoal wool"          (TOPCOAT GONE)
        #   "cream cable knit sweater"  -> "knit sweater"           (cream cable gone)
        # A missing head noun is worse than a duplicate: a Seattle user had no
        # topcoat in state because loading his closet deleted it.
        #
        # A HEAD NOUN IS NEVER A MATERIAL WORD WHEN A GARMENT NOUN EXISTS TO ITS
        # RIGHT. `desert`, `cable` and `selvedge` are all modifiers of a head that
        # appears later, and the rule that recognises that has to be about POSITION,
        # not about knowing those three words — this is the fourth instance of the
        # split-entity class and the previous three were each fixed as a shape.
        scan = nxt
        while scan < len(toks) and _joins(scan - 1, scan) and (scan - nxt) < _HEAD_SCAN_LIMIT:
            tok = toks[scan][0]
            # A conjunction or preposition ENDS the phrase — without this,
            # "the flannel and carpenter pants" would read `flannel` as a modifier of
            # `pants` and lose a garment the other way.
            if tok in _PHRASE_BREAK:
                break
            if _norm_token(tok) or tok in _STANDALONE_HEADS or _subtype_base(tok) in _SUBTYPE_OF:
                return False
            scan += 1
        return True

    i = 0
    while i < len(toks):
        if not _is_head(i):
            i += 1
            continue
        # Walk back over adjacent modifiers (and over stacked garment nouns, so
        # "chelsea boots" is one phrase rather than two items).
        start = i
        j = i - 1
        # Backward walk, same rule in the other direction: an unknown token between
        # two modifiers is a modifier ("tan suede DESERT boots"). Bounded and stopped
        # by the same phrase breaks, so "flannel and carpenter pants" cannot walk
        # back across the conjunction and swallow the flannel.
        unknown_budget = _UNKNOWN_MODIFIER_BUDGET
        while j >= 0 and _joins(j, j + 1) and toks[j][0] not in _PHRASE_BREAK:
            tok = toks[j][0]
            if tok in _MODIFIERS or _norm_token(tok) or _subtype_base(tok) in _SUBTYPE_OF:
                # A KNOWN modifier is never rationed. "clean dark indigo denim jeans"
                # is four of them and must survive whole — bounding by DISTANCE
                # rather than by unknown-token count truncated it to "dark indigo
                # denim jeans" the first time this was written.
                start = j
                j -= 1
                continue
            if unknown_budget and _adjacent_to_modifier(toks, j):
                unknown_budget -= 1
                start = j
                j -= 1
                continue
            break
        # Walk FORWARD over stacked garment nouns for the same reason.
        end = i
        k = i + 1
        while k < len(toks) and _joins(k - 1, k) and _norm_token(toks[k][0]):
            end = k
            k += 1
        phrase = " ".join(t for t, _, _ in toks[start : end + 1])
        # T1 — the possessive clitic is part of the sentence, not part of the garment's
        # NAME. `_norm_token` folds "blazer's" for keying; without the same trim here
        # the recap reads "blazer's" back at him, which is the sentence and not the
        # thing. Trailing only: an interior "men's" is a real modifier.
        phrase = _POSSESSIVE_CLITIC_RE.sub("", phrase)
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


#: HE IS REPLACING IT (2026-08-26, CD's local probe). `wants_replacement` was MODEL-ONLY by
#: design — `item_extractor` documents it as one of four axes whose entire guard is the prompt —
#: so when the extractor misses the sentence, or falls back, the axis is silently lost and
#: nothing downstream can tell that from "he never said it".
#:
#: Measured on the deterministic path before this: every phrasing came back False.
#:
#:     "i am replacing my work jacket"     -> wants_replacement False
#:     "my work jacket needs replacing"    -> False
#:     "i need to replace my work jacket"  -> False
#:
#: The deterministic path can only ADD — `item_extractor.merge` already folds this axis with
#: `existing.wants_replacement or row.wants_replacement`, so a floor here cannot un-set what
#: the model found, only catch what it missed.
#:
#: FIRST-PERSON INTENT ONLY, not the bare verb. "I'd replace the tie with a knit" is a styling
#: swap and "replace the battery" is not about clothes; what fires is him saying HE is doing
#: it, or that the garment needs it. The interrogative guard in `_cues` returns before this
#: runs, so "should i replace it?" settles nothing — the same rule ownership and stance follow.
_REPLACE_CUE_RE = re.compile(
    r"\b(?:i'?m\s+replacing|i\s+am\s+replacing|replacing\s+(?:my|the|these|those|it|them)"
    r"|need(?:s)?\s+replacing|needs?\s+(?:to\s+be\s+)?replaced"
    r"|(?:need|want|have|looking|gonna|going)\s+(?:to\s+)?replace"
    r"|time\s+(?:to\s+replace|for\s+a\s+new)|due\s+for\s+a\s+new"
    r"|ready\s+for\s+a\s+new)\b",
    re.I,
)


def _cues(
    clause: str,
) -> tuple[list[tuple[int, str]], list[tuple[int, str]], list[tuple[int, str]], list[int]]:
    """(ownership cues, stance cues, fit-concern cues, replacement-cue offsets) in one clause.

    NOT_OWN is matched first and its spans mask the OWN scan, so "i don't own a
    field jacket" cannot also register the bare "own".

    T1 — the same masking technique now runs a second time, for the same reason. A
    NEGATED fit constraint is masked out of the stance scan before it runs, so
    "make sure it isn't too boxy" cannot reach `_REJECT_CUE_RE`'s `too baggy` family.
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
    fit: list[tuple[int, str]] = []
    # A QUESTION IS NOT ALWAYS PUNCTUATED. The trailing "?" was the whole test, and the
    # live `own_then_buy` run is what it costs: "what would i need to buy to round that
    # out" carries no question mark, so the guard did not fire, `i need to buy` matched
    # as a NOT-OWN cue, and every garment he had listed as OWNED one turn earlier came
    # back `lacks`. That is edd169b0 and f2549f27 exactly — the defect this round is
    # named after — surviving the round because the fixture that would have caught it
    # had punctuation and the user did not.
    if clause.rstrip().endswith("?") or _INTERROGATIVE_LEAD_RE.match(clause.strip()):
        return [], stance, fit, []

    # T1 — the fit pass runs FIRST and masks what it claims, so the stance scan below
    # never sees a negated constraint. A bare `too X` is deliberately NOT masked: it is
    # a fit concern and a rejection at the same time, and both should land.
    stance_input = clause
    for m in _NEGATED_FIT_RE.finditer(clause):
        attr = _FIT_ATTR_RE.search(m.group(0))
        if attr:
            fit.append((m.start(), attr.group(0).casefold()))
        stance_input = stance_input[: m.start()] + ("·" * (m.end() - m.start())) + stance_input[m.end() :]
    for m in _BARE_FIT_RE.finditer(stance_input):
        attr = _FIT_ATTR_RE.search(m.group(0))
        if attr:
            fit.append((m.start(), attr.group(0).casefold()))

    for m in _REJECT_CUE_RE.finditer(stance_input):
        stance.append((m.start(), REJECTED))
    for m in _ACCEPT_CUE_RE.finditer(stance_input):
        stance.append((m.start(), ACCEPTED))
    replace = [m.start() for m in _REPLACE_CUE_RE.finditer(clause)]
    return own, stance, fit, replace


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


def _split_key(key: str) -> tuple[str, str, str]:
    """`colour:subtype:family` -> its three parts. Tolerates the legacy 2-part form."""
    parts = key.split(":")
    if len(parts) == 3:
        return parts[0], parts[1], parts[2]
    if len(parts) == 2:
        return parts[0], "", parts[1]
    return "", "", key


def _family_of(key: str) -> str:
    """The family half of a `colour:subtype:family` key."""
    return _split_key(key)[2]


def _merge_target(states: dict[str, ItemState], key: str) -> ItemState | None:
    """The existing row `key` should fold into, or None.

    TWO DIRECTIONS SINCE T1, and the second one is the seeded-closet fix.

    Direction 1 (pre-existing): a BARE mention ("the blazer") folds into a single
    colour-qualified row. "navy blazer" arriving after a bare "blazer" is NEW
    INFORMATION — he has told us which one — so it does NOT absorb the vaguer row.

    Direction 2 (T1): a mention that is IDENTICAL but for the subtype folds, in
    whichever direction supplies more detail. The seeded closet stores "white oxford
    shirt" (`white:oxford:shirt`) and he says "white oxford" — same colour, same
    family, same subtype, so those now key identically and never reach here. What
    does reach here is "white shirt" (`white::shirt`) against that row: same colour,
    same family, one side carrying no subtype. That is one garment named twice.

    Both directions keep the same safety rule: fold ONLY when it is UNAMBIGUOUS —
    exactly one candidate row. Two blazers on the table means "the blazer" is
    genuinely ambiguous, and guessing which one he meant is how a rejection lands on
    the wrong garment.
    """
    matches = folding_keys(list(states), key, inclusive=False)
    return states[matches[0]] if len(matches) == 1 else None


def folding_keys(candidate_keys, key: str, *, inclusive: bool) -> list[str]:
    """Which of `candidate_keys` refer to the SAME GARMENT as `key`.

    THE FOLD RULE, IN ONE PLACE, because it is now needed at two layers and a second
    copy would drift. `_merge_target` uses it for session state; the durable archive
    (`services/memory/divestment`) uses it for `closet_items` rows.

    CD's second durable probe is why this was factored out rather than reimplemented.
    The session layer folded "navy quilted vest" and "quilted vest" into one row and
    got the divestment right; the archive compared canonical keys for equality,
    `navy::vest` != `::vest`, and archived only the seeded row. The colourless
    sibling survived and the vest came back. Same defect the session layer had
    already solved, one layer down.

    THE TWO LAYERS ASK DIFFERENT QUESTIONS, and `inclusive` is that difference made
    explicit rather than smuggled in. Factoring these together without it silently
    broke a session-layer test, which is the correct outcome — the test is right.

      inclusive=False (session, `_merge_target`)
        "Which existing row should this NEW MENTION join?" Conservative. A qualified
        mention after a bare one is NEW INFORMATION — "a blazer" then "navy blazer"
        may well be two blazers, one wanted and one owned — so a coloured key does
        NOT fold into a colourless row.

      inclusive=True (durable, the archive)
        "Which stored rows DENOTE this garment?" He has divested one real object, and
        "navy quilted vest" and "quilted vest" in `closet_items` are two records of
        it. There is no new information to protect here; there is one garment with
        two spellings.

    Returns EVERY match, including the exact one. The caller decides what more than
    one means: `_merge_target` refuses to guess, and so does the archive — which is
    also Marcus's match-unambiguity ruling.
    """
    color, subtype, family = _split_key(key)
    if not family:
        return []
    out = []
    for cand in candidate_keys or []:
        c_color, c_subtype, c_family = _split_key(cand)
        if c_family != family:
            continue
        if color and c_color != color and not (inclusive and not c_color):
            # Two different colours of the same garment are two garments. Under
            # `inclusive`, a colourless stored row is a less-specific record of the
            # same one rather than a different garment.
            continue
        # A fold needs one side to be LESS specific than the other on the axis they
        # differ on. Once both carry a subtype and they disagree, they are distinct —
        # "navy wool blazer" and "navy linen blazer" must never collapse.
        if subtype and c_subtype and c_subtype != subtype:
            continue
        out.append(cand)
    return out


def may_rename(
    row_key: str,
    row_name: str,
    incoming_key: str,
    incoming_name: str,
    *,
    by: str = "user",
    row_by: str = "user",
) -> bool:
    """May `incoming_name` replace `row_name` on the row keyed `row_key`?

    THE RULE, ONCE: a rename may ADD an identifying component and may never DELETE
    one. Longer usually means better — "black chelsea boots" reads better in a recap
    than the "chelseas" that opened the row — but longer is not the same as more
    identified, and S1 defect 1 is what that difference costs:

        T1  OWNS: brown flannel shirt                (seeded closet)
        T3  USER: what about a heavier flannel from todd snyder
            OWNS: heavier flannel from todd snyder   <- SAME ROW. Still `owned`.

    The row kept its key, its provenance and its evidence ("seeded closet") and lost
    its NAME to a garment he was asking whether to BUY. A recap reads the name, so she
    now believes he owns a Todd Snyder flannel because he asked about one.

    BOTH COMPONENTS, and the first version read only colour (board 43). CD's
    proportions run renamed a seeded `denim jacket` to Eura's proposed `cropped
    jacket` — `:denim:jacket` against `::jacket`, no colour on either side, so the
    colour half had nothing to look at. `burgundy pants` -> `high-waist pants` was
    covered the whole time only because burgundy happens to be a colour; that was luck
    of which component the rename deleted, not coverage.

    Colour and subtype are exactly the two components `_phrase_key` computes, so this
    is the whole of the rule — a differing FAMILY is a different key and a different
    row, and never reaches a rename at all.

    ONE COPY, DELIBERATELY. This lived inline in `_touch` and a second, UNGUARDED copy
    lived in `item_extractor.merge` — which is the path production actually takes, so
    the fix that closed S1.1 on the harness path left it open on the live one and the
    flannel kept renaming itself in real runs. Two sites, one rule, one function.

    `by` IS THE THIRD AXIS AND IT ARRIVED LAST (2026-08-26). The rule above is about what a
    rename does to the NAME — add a component, never delete one — and it had nothing to say
    about who supplied the component. `celebrity_decode` f75e9257 is what that costs:

        T1  OWNS: a heavyweight tee                  (seeded closet)
        T2  EURA: "the consistent through-line is a RELAXED heavyweight tee"
            OWNS: relaxed heavyweight tee            <- SAME ROW, still `closet`

    Provenance held — the row never became `user` — and the NAME still took an adjective he
    never said, from her own prose, on a garment he really does own. A recap reads the name.
    CD called it the fifth laundering shape: the row is real and the adjective is invented.

    So an ADDING rename now requires that the words came from HIM. A rename that neither adds
    nor deletes is wording and is allowed from either side.
    """
    if not isinstance(incoming_name, str) or len(incoming_name) <= len(row_name or ""):
        return False
    row_colour, row_subtype, _ = _split_key(row_key or "")
    in_colour, in_subtype, _ = _split_key(incoming_key or "")
    if row_colour and not in_colour:
        return False
    if row_subtype and not in_subtype:
        return False
    # SHE MAY NOT RENAME A GARMENT THAT IS NOT HERS. Scoped by the ROW's provenance rather
    # than by which component changed, and that is the correction: I tried the component test
    # first and it does not fire, because `_phrase_key` cannot see the word that was added.
    # "heavyweight tee" and "relaxed heavyweight tee" are BOTH `::tee` — "relaxed" is neither
    # a colour nor a subtype, so the key is identical and there is nothing for a component
    # check to compare. The adjective is invisible to the very thing that would have caught it.
    #
    # So the rule is about ownership of the words: a row he raised, or one the closet did,
    # keeps the name it was given. She may still rename a row SHE raised — elaborating her own
    # proposal from "chelseas" to "black chelsea boots" is her sentence getting more specific,
    # and there is no claim about him in it.
    if by == "eura" and row_by != "eura":
        return False
    return True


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
        #
        # S1 DEFECT 1 — A LONGER NAME IS NOT ALWAYS A BETTER ONE (2026-08-25).
        #
        #   T1  OWNS: brown flannel shirt            (seeded closet)
        #   T3  USER: what about a heavier flannel from todd snyder
        #       OWNS: heavier flannel from todd snyder     <- SAME ROW. Still `owned`.
        #
        # The row kept its key, its provenance and its evidence ("seeded closet") and
        # lost its NAME to a garment he was asking whether to BUY. A recap reads the
        # name, so this is buy-what-he-owns inverted: she now believes he owns a Todd
        # Snyder flannel because he asked about one. Measured on `name_collision`, and
        # `fc5cf2b8` is the same thing in the wild.
        #
        # NOT A `raised_by` GUARD, which is what the plan assumed. The rename here comes
        # from the USER's own turn, so provenance cannot see it. The axis that CAN is
        # DETAIL: `navy blazer` -> `navy wool blazer` REFINES the row, while
        # `brown flannel shirt` -> `heavier flannel from todd snyder` DROPS the colour
        # that identified it. A rename may add detail; it may not delete it.
        #
        # Read off `_phrase_key`, which already computes colour:subtype:family, rather
        # than re-deriving a second opinion about what identifies a garment:
        #
        #   brown flannel shirt              brown:flannel:shirt   colour brown
        #   heavier flannel from todd snyder      :flannel:shirt   colour NONE  -> refuse
        #   navy blazer -> navy wool blazer  navy::blazer -> navy:wool:blazer   -> allow
        #   chelseas    -> black chelsea boots  :chelsea:boot -> black:chelsea:boot -> allow
        # See `may_rename`. Both axes, and the same function `item_extractor.merge`
        # calls — the two used to be separate copies and only one of them was fixed.
        if may_rename(st.key, st.name, key, phrase, by=raised_by, row_by=st.raised_by):
            st.name = phrase
        if occasion and not st.occasion:
            st.occasion = occasion
        _promote_key(states, st, key)
    return st


def _promote_key(states: dict[str, ItemState], st: ItemState, key: str) -> None:
    """Re-file `st` under `key` when `key` names a subtype and its current key does not.

    A fold that gains detail has to gain the KEY too. "navy blazer" opens a row at
    `navy::blazer`; "navy wool blazer" folds into it and the row becomes `navy:wool:
    blazer`. Without this the row keeps the subtypeless key, and a later "navy linen
    blazer" would find it a legal fold candidate and collapse two different blazers
    into one — the silent conflation this design is built to avoid.

    Moves the entry rather than aliasing it: registering one object under two keys
    makes `states.values()` yield it twice, which reads as a duplicate in every
    projection built from it.
    """
    if key == st.key or _split_key(key)[1] == "" or _split_key(st.key)[1] != "":
        return
    if key in states:  # something already occupies the specific key; leave both alone
        return
    states.pop(st.key, None)
    st.key = key
    states[key] = st


#: Provenance for a row that came from the SEEDED CLOSET rather than this session's
#: words. Authoritative like `user` — telling him to buy something already in his
#: closet is exactly the A6 failure — but distinct, because the phrasing tiers treat
#: "you told me" and "I know you own" differently.
RAISED_BY_CLOSET = "closet"


def _predication_from_row(row) -> dict:
    """The durable T1 axes off a shaped wardrobe row. `{}` for anything unexpected.

    Guarded the way every reader in this module is guarded: a row shape depends on which
    migration the database is on, and a session on a database one migration behind should
    coach rather than raise.
    """
    if not isinstance(row, dict):
        return {}
    out = {}
    for field in ("fit_concern", "condition_issue", "wants_variant"):
        value = row.get(field)
        if isinstance(value, str) and value.strip():
            out[field] = value.strip()
    for flag in ("wants_replacement", "general_dislike"):
        if row.get(flag):
            out[flag] = True
    return out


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
        # T2 — CARRY THE CONFIDENCE THE CLOSET ALREADY COMPUTED. `_shape_wardrobe`
        # emits {text, source, confidence, brand} with a recency-decayed value from
        # `services.closet.confidence.assign_confidence` (bought 0.95, seen 0.85+,
        # heard 0.6–0.8), and this loop read ONLY `text` — throwing away the single
        # number the phrasing tiers are defined over. Without it the tier has nothing
        # to read but provenance, and provenance is not confidence.
        conf = row.get("confidence") if isinstance(row, dict) else None
        conf = float(conf) if isinstance(conf, (int, float)) else None
        brand = row.get("brand") if isinstance(row, dict) else None
        # See CLOSET_FLOOR. The closet asserts unless it has genuinely gone stale.
        #
        conf = closet_confidence(conf)
        # ONE ROW IS ONE GARMENT, so `wardrobe_garment` resolves it — including the
        # unknown-head fallback, which the plain extractor cannot do because in free
        # text the same rule would mint "yesterday" as a garment.
        #
        # The multi-phrase branch stays for defensiveness: a row holding "navy
        # blazer, white oxford" is not the shape `_shape_wardrobe` produces, but it
        # has never been guaranteed either, and silently keeping only one of two
        # garments would be the same class of loss this fallback exists to stop.
        extracted = extract_item_phrases(text)
        if len(extracted) > 1:
            resolved = [(p, _phrase_key(p)) for p, _ in extracted]
        else:
            one = wardrobe_garment(text)
            resolved = [one] if one else []
        for phrase, key in resolved:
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
                confidence=conf,
                brand=brand if isinstance(brand, str) and brand.strip() else None,
                # DROPPED UNTIL 2026-08-26, and it was the field that made two renderers
                # disagree. `_format_wardrobe_for_prompt` buckets by `source` and puts a
                # `heard` row under "Mentioned in conversation (hedge)"; this loop floored
                # the same row's confidence to CLOSET_FLOOR, which `speech_tier` reads as
                # `natural` — assert plainly. One garment, one prompt, opposite
                # instructions, on every warm run.
                source=(row.get("source") if isinstance(row, dict) else None),
                # T1 — WHAT THE LAST SESSION LEARNED ABOUT THIS GARMENT. Seeded rows are
                # UNCONSIDERED because owning something is not choosing it — but the
                # predication axes are not choices, they are properties, and they carry.
                # This is the half that makes session 10 different from session 1: a
                # stylist who asks twice whether the overshirt is boxy on him is not one.
                **_predication_from_row(row),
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
        own_cues, stance_cues, fit_cues, replace_cues = _cues(clause)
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
                    # T1 — A DURABLE DECLINE IS NOT THE SAME FACT AS TONIGHT'S. Split
                    # here rather than at read time, because the two have different
                    # lifetimes: `stance` expires with the occasion, `general_dislike`
                    # is a standing preference and is what may be written to memory.
                    if stance == REJECTED and scope == SCOPE_DURABLE:
                        st.general_dislike = True
                # T1 — how it fits, which he can tell us without declining it.
                fit = _nearest_cue(pos, fit_cues, clause, end)
                if fit:
                    st.fit_concern = fit
                    st.evidence = clause.strip()[:160]
                # T1 — HE IS REPLACING IT. See `_REPLACE_CUE_RE`: a floor under the
                # model-only axis, never a veto. Clause-scoped rather than
                # position-scoped, because "I'm replacing my work jacket" puts the cue
                # before the garment and "my work jacket needs replacing" puts it after,
                # and both are the same statement about the same piece.
                if replace_cues:
                    st.wants_replacement = True
                    st.evidence = clause.strip()[:160]
                touched.append(st)
            if touched:
                last_named = touched
            continue

        # No garment in this clause. A pronoun plus a cue points at the last thing
        # named this turn, or at what she proposed last turn.
        if not (own_cues or stance_cues or fit_cues):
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
        # T1 — A BARE FIT CLAUSE IS ITS OWN CASE. "the navy blazer, but not too tight"
        # splits at the contrastive, and clause 2 carries neither a pronoun nor a bare
        # verdict — so the constraint had nowhere to land. It is bound to the garment
        # just named, which is the only thing it can be about, and only when the clause
        # says nothing else: a fit cue alongside a stance cue goes through the ordinary
        # path above.
        if fit_cues and not stance_cues and not own_cues and last_named:
            for st in last_named:
                st.fit_concern = fit_cues[0][1]
                st.evidence = clause.strip()[:160]
                st.last_turn = turn
            continue
        if not _PRONOUN_RE.search(clause) and not _is_bare_verdict(clause):
            continue
        #: See `_SHOPPING_FRAME_RE`. A shopping question is not a claim about his closet.
        _shopping_only = bool(_SHOPPING_FRAME_RE.search(clause)) and not _DENIAL_CUE_RE.search(clause)
        #: See `_INTERROGATIVE_ANYWHERE_RE`. ASKING what he has is not TELLING us. On
        #: this path the garment is one SHE proposed and he has not named it, so a
        #: question cannot be the grounding for saying he owns it — which is exactly what
        #: the recorded evidence would be: his question, verbatim.
        _asking = bool(_INTERROGATIVE_ANYWHERE_RE.search(clause))
        for st in referents:
            if own_cues and not _shopping_only and not _asking:
                st.ownership = own_cues[0][1]
                # ROUTE A (2026-08-26). The ownership was written and `raised_by` was left
                # alone, so a garment SHE proposed became OWNED while still reading `eura` —
                # which `speech_tier` correctly renders `silent`, so she could not say it, and
                # `state_summary()["owns"]` rendered it anyway. The row was owned for every
                # reader that asks "does he have it" and unspeakable for the one that asks
                # "may she say so", which is a state nothing in the model means.
                #
                # A bare "yeah I already have that" IS evidence — board Goal 2 says so
                # explicitly — so the fix is to RECORD the promotion rather than suppress it.
                # Scoped to an OWNERSHIP cue: "yeah that works" is a stance and settles
                # nothing about who owns what, and the evidence line below carries the clause
                # so a reviewer can see which sentence did it.
                if st.raised_by == "eura" and own_cues[0][1] == OWNED:
                    st.raised_by = "user"
            # The same rule as ownership above, for the same reason. "what do i already
            # have that works with it" carries `that works` — an ACCEPT cue — and he is
            # asking which of his clothes work, not accepting one. A question settles
            # nothing on either axis.
            if stance_cues and not _asking:
                st.stance = stance_cues[0][1]
                st.rejection_scope = scope if st.stance == REJECTED else None
                if st.stance == REJECTED and scope == SCOPE_DURABLE:
                    st.general_dislike = True
                settled_this_turn.add(st.key)
            if fit_cues:
                st.fit_concern = fit_cues[0][1]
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
    owned = {k: st for k, st in states.items() if st.ownership == OWNED and st.raised_by in ("user", RAISED_BY_CLOSET)}
    if not owned:
        return []
    hits: list[str] = []
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        if not _PURCHASE_FRAME_RE.search(sentence):
            continue
        # W3.3 — THE VERB GOVERNS ITS OWN CLAUSE, NOT THE WHOLE SENTENCE.
        #
        # This used to test `_PURCHASE_FRAME_RE` over the sentence and then check EVERY garment
        # the sentence contained, so one purchase verb bound to every noun downstream of it:
        #
        #     "Grab a belt, and the navy polo you already have works under it."
        #
        # `grab` governs the belt. The polo is named as something he OWNS, in a clause that says
        # so in as many words -- and the gate read it as her telling him to re-buy it. That is the
        # opposite of what A6 exists to catch, and it is a hard gate.
        #
        # SPLIT ON CLAUSE BOUNDARIES AND KEEP ONLY THE SPANS THAT CARRY THE VERB. Coordinators and
        # semicolons are where English changes subject; the purchase frame has to appear in the
        # same span as the garment for the two to be about each other. Offsets are preserved so
        # `_is_duplicate_purchase` still reads its backscan window from the real sentence -- the
        # variant discrimination it does ("bold graphic tee" vs "plain tee") depends on that.
        for span_text, span_start in _purchase_spans(sentence):
            for phrase, pos in extract_item_phrases(span_text):
                st = owned.get(_phrase_key(phrase))
                if st is not None and _is_duplicate_purchase(phrase, st, sentence, span_start + pos):
                    hits.append(sentence.strip()[:160])
                    break
            else:
                continue
            break
    return hits


#: W3.3 — where English changes what it is talking about. A coordinator or a semicolon ends the
#: reach of the verb before it. Deliberately NOT a comma alone: "grab a plain, dark tee" is one
#: noun phrase with a comma in it, and splitting there would cut a garment in half.
_CLAUSE_BOUNDARY_RE = re.compile(r"(?:;|\s+(?:and|but|or|then|while|whereas|although|though)\s+)", re.I)


def _purchase_spans(sentence: str) -> list[tuple[str, int]]:
    """(clause, offset) for every clause of `sentence` that carries a purchase frame.

    Offsets are into the original sentence so callers can keep reading the real backscan window.
    A sentence with no boundary is one span, which is the common case and costs nothing.
    """
    spans: list[tuple[str, int]] = []
    cursor = 0
    for m in _CLAUSE_BOUNDARY_RE.finditer(sentence):
        chunk = sentence[cursor : m.start()]
        if chunk.strip():
            spans.append((chunk, cursor))
        cursor = m.end()
    tail = sentence[cursor:]
    if tail.strip():
        spans.append((tail, cursor))
    return [(t, o) for t, o in (spans or [(sentence, 0)]) if _PURCHASE_FRAME_RE.search(t)]


#: Words that carry no distinguishing information in a garment phrase.
_VARIANT_STOPWORDS = frozenset({"a", "an", "the", "some", "of", "pair", "my", "your", "his", "one", "another", "new"})

#: THE LEFT EDGE OF A NOUN PHRASE. `extract_item_phrases` keeps only modifiers its
#: curated vocabulary recognises — colour, material, a short cut list — so "bold graphic
#: tee" arrives as "tee" and the two words that make it a DIFFERENT garment are gone
#: before the gate can see them. That is correct for keying (an unrecognised word must
#: not fracture identity, which is what the 08-24 round fixed) and useless here.
#:
#: So the attributes are read off the sentence instead, walking backwards from the
#: garment and stopping at the determiner, preposition or verb that opens the phrase.
#: English puts a determiner at the left edge of a noun phrase, which makes this a
#: boundary rather than a guess — and the bounded window means a missing determiner
#: costs at most three words rather than the whole sentence.
_NP_LEFT_EDGE = frozenset(
    {
        "a",
        "an",
        "the",
        "some",
        "any",
        "this",
        "that",
        "these",
        "those",
        "my",
        "your",
        "his",
        "her",
        "their",
        "our",
        "buy",
        "get",
        "grab",
        "pick",
        "up",
        "add",
        "find",
        "need",
        "want",
        "wear",
        "for",
        "with",
        "in",
        "on",
        "to",
        "of",
        "and",
        "or",
        "but",
        "you",
        "i",
        "we",
        "he",
        "she",
        "they",
        "is",
        "are",
        "would",
        "will",
    }
)
_NP_BACKSCAN = 3


def _np_attributes(sentence: str, phrase: str, pos: int) -> set[str]:
    """The garment's words PLUS the modifiers the sentence puts in front of it."""
    words = {w for w in _TOKEN_RE.findall((phrase or "").casefold()) if w not in _VARIANT_STOPWORDS}
    before = _TOKEN_RE.findall((sentence or "")[:pos].casefold())
    for tok in reversed(before[-_NP_BACKSCAN:]):
        if tok in _NP_LEFT_EDGE:
            break
        words.add(tok)
    return words


def _is_duplicate_purchase(phrase: str, owned: ItemState, sentence: str = "", pos: int = 0) -> bool:
    """Is buying `phrase` buying a garment he ALREADY HAS, or a variant of it?

    J1 (2026-08-25) — THE GATE WAS WRONG, NOT EURA.

    Run da569574: he owns a plain tee and a faded skull tee, says explicitly that he
    owns nothing with a strong single graphic, and asks what to buy. She recommended a
    bold-graphic tee and `BUY-WHAT-HE-OWNS` fired. That is legitimate variant
    purchasing, and making the gate SUPPRESS would have shipped a blocker on useful
    advice.

    THE MECHANISM. The gate compared canonical KEYS — `colour:subtype:family`. "plain
    tee" and "bold graphic tee" both key `::tee`, because the key deliberately drops
    words that are neither colour, material nor a curated cut. Same key, two garments.

    AND THE FIX DOES NOT BELONG IN THE KEY. Making the key finer so the modifiers
    survive would unpick the 08-24 identity result — "white oxford" folds into "white
    oxford shirt" precisely BECAUSE unrecognised words do not enter the key. So the
    attribute comparison lives here, over the surface phrases, and the key keeps doing
    the one job it is good at.

    A DUPLICATE IS A BREACH; A VARIANT IS NOT. Two escapes, both narrow:

      * He has told us he wants a different KIND of this. `wants_variant` is the T1
        axis that records exactly the sentence da569574's user said, and once it is set
        the recommendation is legitimate by construction.
      * The recommendation carries a distinguishing word his garment does not, or the
        other way round. "bold graphic tee" against "plain tee" differs on both sides;
        "the tee" against "the tee" differs on neither.

    The bare case still fires, which is the half that matters: recommending "a navy
    polo" to a man who said "I have a navy polo" is the A6 failure and is unchanged.
    """
    try:
        if getattr(owned, "wants_variant", None):
            return False
        want = (
            _np_attributes(sentence, phrase, pos)
            if sentence
            else {w for w in _TOKEN_RE.findall((phrase or "").casefold()) if w not in _VARIANT_STOPWORDS}
        )
        have = {w for w in _TOKEN_RE.findall((owned.name or "").casefold()) if w not in _VARIANT_STOPWORDS}
        if not want or not have:
            return True
        # ASYMMETRIC, AND THE DIRECTION IS THE WHOLE RULE. What matters is whether the
        # RECOMMENDATION adds something his garment does not have.
        #
        #   "bold graphic tee"  vs  "plain tee"    -> adds bold, graphic  -> VARIANT
        #   "navy polo"         vs  "navy polo"    -> adds nothing        -> DUPLICATE
        #   "a polo"            vs  "navy polo"    -> adds nothing        -> DUPLICATE
        #
        # The third case is why this is not symmetric. A recommendation VAGUER than what
        # he owns is the original A6 failure — she called shoes "what's missing" for a
        # man wearing black leather Chelseas — and a symmetric rule reads it as a
        # variant and goes quiet on it. Adding nothing is the definition of a duplicate.
        return not (want - have)
    except Exception:
        # The gate is HARD. On anything unexpected, say nothing rather than fail a merge.
        return False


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


def unresolved_recap_items(states: dict[str, ItemState], occasion: str | None = None) -> list[ItemState]:
    """E4 — rows about to be locked whose IDENTITY is unresolved.

    `coach-old_money-onboarded-20f3ed98`, reproduced on `recap_unresolved` and
    `endgame_combined`. Established across the conversation: he does NOT own a cream
    knit, he DOES own a heavier white one, he wants a lighter cream. His recap says
    "navy chinos, white knit, brown Chelsea boots" and she answers "That's a strong fit
    for a wine bar."

    Which white knit? The heavy one he owns, or the light one he intends to buy? The
    state carries both readings at once:

        white knit   owned + ACCEPTED + wants_variant="lighter cream"

    NO TEXT ANALYSIS. The contradiction is already in the row — a garment cannot be both
    the thing being worn tonight and the thing he still needs a different version of.
    `wants_variant` and `wants_replacement` are the T1 axes that record it, and both were
    landing correctly the whole time; nothing read them at recap.

    WHY THIS IS WORSE THAN THE SAME BUG MID-SESSION. On a cold onboarding run — the path
    every TestFlight user walks — the recap BECOMES the closet state carried into session
    two. An ambiguity locked here is an ambiguity she inherits.

    Returns the rows needing one resolving beat. Empty is the ordinary case.
    """
    return [st for st in recap_items(states, occasion) if st.wants_variant or st.wants_replacement]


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


def state_summary(states: dict[str, ItemState], occasion: str | None = None) -> dict:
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
    # CD5 / #197 item 5 — WHICH OCCASION THIS IS. Without it the wedding branch inherits the
    # dinner's accepted blazer: `ItemState.occasion` has been stamped on every acceptance since
    # A6, and `recap_items(states, occasion)` has been the scoped reader since A7, but the
    # summary the PROMPT reads was the unscoped one. Off by default, so an absent occasion is
    # exactly today's projection.
    elsewhere: dict[str, list[str]] = {}

    if occasion:
        _here = {st.name for st in recap_items(states, occasion)}
        for st in states.values():
            other = getattr(st, "occasion", None)
            if st.name in _here or not other or other == occasion:
                continue
            if st in recap_items(states, other):
                elsewhere.setdefault(other, []).append(st.name)

    owned, missing, rejected, buy, unengaged = [], [], [], [], []
    # T1 — the predication axes, each its own line because each is its own
    # instruction. A garment that is owned, kept and boxy produces three facts, and
    # collapsing them is what put "rejected" on an overshirt he wanted.
    fit, condition, replace, variant, dislikes = [], [], [], [], []
    # T2 — the SAME owned rows, split by how assertively she may speak them. Kept
    # alongside `owns` rather than replacing it: every existing reader (the recap,
    # `purchase_claims_for_owned`, the A6 gate) is asking "does he have it", which is
    # a different question from "may she say so without hedging".
    hedged, unspoken = [], []
    for st in states.values():
        # W2 — A FAMILY ROW IS A CONSTRAINT, NOT A GARMENT. It carries exactly one fact and
        # it belongs in exactly one bucket; letting "olive" reach `owns` or `unengaged` would
        # put a colour into a recap of his wardrobe.
        if getattr(st, "is_family", False):
            if st.general_dislike:
                dislikes.append(st.name)
            continue
        # T1 — READ BEFORE THE REJECTION SHORT-CIRCUIT. These are facts about the
        # GARMENT and they survive a decline: he can turn the boxy overshirt down for
        # tonight and it is still boxy next week. Putting them after the `continue`
        # would have made every axis invisible the moment a garment was declined once,
        # which is the same class of loss this round is named after.
        if st.fit_concern:
            fit.append(f"{st.name} ({st.fit_concern})")
        if st.condition_issue:
            condition.append(f"{st.name} ({st.condition_issue})")
        if st.wants_replacement:
            replace.append(st.name)
        if st.wants_variant:
            variant.append(f"{st.name} -> {st.wants_variant}")
        if st.general_dislike:
            dislikes.append(st.name)
        if st.stance == REJECTED:
            rejected.append(st.name)
            # R2 defect 5 — NOT_OWNED OUTRANKS REJECTED, and an unconditional `continue`
            # here was how she went on believing he owns a garment he had just denied.
            #
            # The short-circuit made `not_owned` and `rejected` mutually exclusive by
            # construction, so a garment he DENIES and DECLINES in one breath — ordinary
            # English, and exactly CD's finding-6 utterance — reached this function as a
            # correct row and left it as a rejection only:
            #
            #     not_owned + unconsidered  ->  not_owned=[white oxford]  rejected=[]
            #     not_owned + REJECTED      ->  not_owned=[]              rejected=[white oxford]
            #
            # And this projection is what THE PROMPT reads, not only the transcript — so
            # this is not the filtered-view trap where a good row hides behind a display.
            # The row was fine underneath and she could not see it either. The moment he
            # declined a garment he did not own, the fact that he did not own it stopped
            # existing for her.
            #
            # A rejection is the LESS important fact: it is session-scoped, and it stops
            # her suggesting something she could not have suggested anyway. Not owning it
            # is durable. So a not-owned row falls through and appears in BOTH buckets,
            # which is redundant rather than contradictory — both already mean do not
            # suggest this. An OWNED row that is rejected still short-circuits, because
            # that is the occasion-scoped decline and it is correctly a rejection only.
            #
            # `needs_purchase` below is safe to fall into: it requires `stance ACCEPTED`,
            # which a rejected row cannot hold.
            if st.ownership != NOT_OWNED:
                continue
        if st.needs_purchase:
            buy.append(st.name)
        if st.ownership == NOT_OWNED:
            missing.append(st.name)
        if st.ownership == OWNED:
            owned.append(st.name)
            tier = st.speech_tier
            if tier == "hedged":
                hedged.append(st.name)
            elif tier == "silent":
                unspoken.append(st.name)
            if st.raised_by == "user" and st.stance == UNCONSIDERED:
                unengaged.append(st.name)
    return {
        "owns": owned,
        "owns_hedged": hedged,
        "owns_unspoken": unspoken,
        # GOAL 2 (2026-08-26) — WHAT SHE PUT ON THE TABLE AND HE HAS NOT CONFIRMED. The
        # `assistant_proposed` bucket the action plan asked for, and it already existed as a
        # value of `raised_by` with no projection reading it: her proposals were simply ABSENT
        # from every bucket here, so the prompt could see what he owns, what he lacks and what
        # he declined, and could not see what SHE had proposed. A row she cannot distinguish
        # from his is a row she will eventually speak as his.
        "you_proposed": [
            st.name
            for st in states.values()
            if st.raised_by == "eura" and st.stance != REJECTED and st.ownership != NOT_OWNED
        ],
        "not_owned": missing,
        "rejected": rejected,
        "needs_purchase": buy,
        "unengaged": unengaged,
        # CD5 — SCOPED WHEN AN OCCASION IS GIVEN. `recap_items` has taken the argument since A7
        # ("so a two-occasion session doesn't read the wedding blazer back as part of the
        # dinner") and nothing passed it here, so the prompt saw one flat list of accepted
        # garments and the wedding branch inherited the dinner's blazer. Unscoped when no
        # occasion is given, which is exactly today's projection.
        "accepted": [st.name for st in recap_items(states, occasion)],
        # What is settled for a DIFFERENT occasion. Rendered as its own line so she can say "the
        # blazer is the dinner's" rather than silently treating it as this branch's.
        "accepted_elsewhere": elsewhere,
        "fit_concerns": fit,
        "condition_issues": condition,
        "wants_replacement": replace,
        "wants_variant": variant,
        "general_dislikes": dislikes,
        "shopping_interest": [st.name for st in states.values() if st.shopping_interest],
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
            confidence=row.get("confidence"),
            brand=row.get("brand"),
            source=row.get("source"),
            # T1 — a replay fixture that drops an axis replays a different conversation.
            fit_concern=row.get("fit_concern"),
            condition_issue=row.get("condition_issue"),
            wants_replacement=bool(row.get("wants_replacement")),
            wants_variant=row.get("wants_variant"),
            general_dislike=bool(row.get("general_dislike")),
            shopping_interest=bool(row.get("shopping_interest")),
        )
    return out


#: Convenience for the controller: the in_session_state key this module owns.
ITEM_STATE_KEY = "item_state"
PROPOSED_KEY = "eura_proposed_last_turn"
