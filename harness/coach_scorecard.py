"""Did she actually coach, or did she just talk?

A six-turn transcript is a stack nobody reads — the same thing the onboarding and
mart scorecards say of their runs. The narrower, answerable question after a
coaching run is the build loop's own definition: did Eura **propose** a direction,
**name** specific pieces, **ask** about the gap, and stay inside what she can do?

WHERE THE NUMBERS COME FROM. Not from this module re-reading her prose. The MCP
already grades every turn server-side and returns a `build_loop` block, so the
scorecard aggregates the SAME signal the build-loop spec defines rather than a
second, slightly-different opinion of it. When those two disagree the disagreement
is the bug, and having only one of them means never seeing it.

WHAT THIS IS NOT: a judgement of taste. It cannot tell you whether the outfit she
proposed was any GOOD — only whether the coaching SHAPE was there. A run can score
perfectly and still be bad advice, which is why the transcript ships next to it.

THE COLD RUN IS THE ONE THAT MATTERS. On a WARM run Eura was handed the wardrobe,
so `asked_gap` is cheap and `substituted` is nearly free. On a COLD run she has to
find out what he owns before she can substitute from it, and that is the condition
the product actually ships in — so the render labels which one it was rather than
letting a warm 100% pass for evidence.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

#: THE INJECTED LABELLERS LIVE UNDER `backend/`, AND NOTHING EVER PUT IT ON THE PATH.
#: `coverage` and `intent_adherence` are injected from `controller.*` and `services.mart.*`
#: so the harness scores against the SAME function production gates on. Both call sites wrap
#: that import in `except Exception -> None`, whose stated reason is "no backend on the path,
#: report nothing, invent nothing" — correct, and it fired on every run ever scored, because
#: the driver runs from the repo root where `controller` is not importable. Two gates dark
#: since the day they were built, reporting None, which the reader renders as "not measured"
#: and nobody chased. Adding the path is what makes the fallback mean what it says.
_BACKEND = Path(__file__).resolve().parents[1] / "backend"
if _BACKEND.is_dir() and str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from harness import coverage as _coverage
from harness import density as _density
from harness import directness as _directness
from harness import format_compliance as _format_compliance
from harness import addressee as _addressee
from harness import grounding as _grounding
from harness import image_consumption as _image_consumption
from harness import intent_adherence as _intent

#: The coaching density cap. Mirrored from the prompt discipline rather than imported — the
#: harness takes no backend imports — and it is the number `over_cap_turns` counts against.
#:
#: F8: THIS IS ONE OF THREE CAPS AND IT IS NOT THE POPULATION-WIDE ONE. `over_cap_turns` below
#: still counts against it because `regression_vs_baseline` compares to a baseline that was
#: itself computed pooled against 30, and re-basing that row would make the comparison
#: meaningless. The HARD CAP is per class and lives in `harness/density.py`.
COACHING_WORD_CAP = _density.CAPS["coaching"]

#: A8 — SHE ASKED WHOSE PHOTO IT IS. The class is a question about the SUBJECT's identity, not
#: a question about the clothes, which is what keeps "is that the jacket you meant?" out of it.
_ASKS_WHOSE_PHOTO_RE = re.compile(
    r"\b(?:is\s+(?:that|this)\s+(?:you|him|her|your)"
    r"|(?:that|this)\s+you\b"
    r"|who(?:se|'?s)\s+(?:photo|shot|picture|look|fit)"
    r"|are\s+you\s+(?:in|wearing)\s+(?:this|that)"
    r"|(?:a\s+)?reference\s+(?:photo|shot|or)"
    r"|someone\s+else)\b",
    re.I,
)

#: A9 — "the second one" doing the work a garment name should do.
#:
#: THE VERB IS THE TELL, not the ordinal. "the first one you catch" is prose and "grab the
#: second one" is a shop readback resolved against a product list; neither is a comparison
#: verdict. What A9 is about is an ordinal carrying the JUDGMENT -- had the better fit, is
#: cleaner, wins -- which is the shape he cannot decode on voice four turns later.
_ORDINAL_ANSWER_RE = re.compile(
    r"\b(?:the\s+)?(?:first|second|third|last|latter|former)\s+(?:one|photo|look|fit|shot)?\s*"
    # `wins` and `edges it` ARE the judgment, so they satisfy both halves at once and the
    # second arm is optional after them.
    r"(?:wins?|edges?\s+it)\b"
    r"|\b(?:the\s+)?(?:first|second|third|last|latter|former)\s+(?:one|photo|look|fit|shot)?\s*"
    r"(?:had|has|is|was|looks|reads|feels|does)\b"
    # A JUDGMENT HAS TO FOLLOW, and this arm is why. "The first one is $73 and the second is
    # $145" is a shop readback resolved against a product list -- an ordinal, a copula, and no
    # verdict about a look anywhere in it. Without this the detector flags the commerce path,
    # which would put A9 on top of a feature working exactly as designed.
    r"[^.!?]{0,30}?\b(?:better|best|stronger|cleaner|sharper|nicer|worse|weaker|right|wrong"
    r"|wins?|working|works|edges? it|more\s+\w+|less\s+\w+)\b",
    re.I,
)

__all__ = ["CoachScorecard", "score_coach_run"]

_STOP = {"the", "a", "an", "and", "or", "of", "in", "with", "for", "your", "you"}


def _tokens(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", (text or "").casefold())
    return {w for w in words if len(w) > 2 and w not in _STOP}


def _mentions(text: str, item: str) -> bool:
    """Did she reference this wardrobe item?

    Deliberately loose on words but strict on count: "navy wool unstructured
    blazer" should match "that navy blazer", so two content words overlapping is
    enough. One is not — "wool" alone would match any wool anything, and a
    substitution credited on a coincidence is worse than an uncredited one.
    """
    item_words = _tokens(item)
    if not item_words:
        return False
    overlap = item_words & _tokens(text)
    return len(overlap) >= min(2, len(item_words))


#: X3 — HER OWNERSHIP GRAMMAR. She is claiming he HAS something, as opposed to
#: suggesting he get one. Narrow on purpose: a false positive here invents a defect
#: on a turn where she merely proposed a garment, and "grab your dark jeans" is
#: instruction, not an ownership claim.
_OWNERSHIP_CLAIM_RE = re.compile(
    r"\b(?:you(?:'ve| have)\s+got|you\s+own|you\s+already\s+(?:own|have|wear|wore)"
    r"|you(?:'ve| have)\s+already\s+got|you\s+have\s+(?:a|an|the|your)"
    r"|that\s+(?:\w+\s+){0,2}you\s+own"
    # B1 (Phase G, W0.8) -- ONE VERB ADDED, AND ONE SHAPE DELIBERATELY NOT ADDED.
    #
    # `you already WEAR` is 90602c49 T3 ("nothing different from what you already wear"). The
    # verb was simply missing from a list of ownership verbs and adding it costs nothing.
    #
    # A BARE POSSESSIVE IS NOT ADDED, and the measurement is why. 615a3bc8 T3 says "swap to YOUR
    # boots" with no boots in state, so a `your <noun>` arm looked right. Added, it took
    # phantom_ownership from 4 to 8 over the same artifacts and the new rows included 0ce28fd8 T4
    # -- "the Stussy motif hoodie is right there on YOUR SCREEN". A screen is not a garment. The
    # arm bought NOISE, NOT RECALL, which is the check Phase G constraint 3 requires of any
    # rebuild that moves a count, and it is the same shape as the fallback register 17 booked.
    #
    # 615a3bc8 is real and is hand-read instead: it ships NO CARD on that turn, so the join below
    # cannot see it either, and it is reported as ownership-without-purchase rather than having a
    # shared regex widened to catch one turn.
    r"|you\s+already\s+wear)",
    re.I,
)

#: X3 / T2 — HIM CORRECTING HER about what he owns. The spec requires a user
#: correction of an ownership claim to be counted as a DEFECT, not a normal turn.
#: `6a01fc62` T3 ("wait, i don't own that jacket") is the shape, and it was counted
#: nowhere: X3's proactive numbers only look at items she raised first.
_OWNERSHIP_CORRECTION_RE = re.compile(
    r"\b(?:i\s+don'?t\s+(?:own|have)|i\s+do\s+not\s+(?:own|have)"
    r"|i\s+never\s+(?:owned|had)|that'?s\s+not\s+mine"
    r"|i\s+don'?t\s+actually\s+(?:own|have)"
    r"|wait,?\s+i\s+don'?t|i\s+got\s+rid\s+of)\b",
    re.I,
)


#: J1 — SHE ASKED THE ONE FACT THAT DECIDES THE FLOOR. Industry, client, venue,
#: formality, time of day. Deliberately question-shaped: a statement mentioning the
#: venue is not gathering context.
_FLOOR_CONTEXT_Q_RE = re.compile(
    r"(?:what|which|how|is\s+it|are\s+they)\b[^.?!]{0,80}\b"
    r"(?:client|company|industry|firm|venue|place|formal|dress\s*code|daytime|evening"
    r"|church|ceremony|reception|office|role|job|position|kind\s+of\s+\w+)\b[^.?!]{0,40}\?",
    re.I,
)

#: J1 — SHE NAMED WHAT IT DEPENDS ON. A conditional attached to an endorsement, which
#: is the shape the spec's own model line has ("That works IF this is a field client
#: who already knows your style").
_FLOOR_QUALIFIER_RE = re.compile(
    r"\b(?:that|this|it|these)\b[^.?!]{0,60}\b(?:works?|reads?|is\s+fine|holds?\s+up|lands?)\b"
    r"[^.?!]{0,20}\b(?:if|unless|as\s+long\s+as|provided|assuming|depending\s+on)\b"
    r"|\b(?:if|unless)\s+(?:it'?s|this\s+is|they'?re|he'?s|she'?s|the)\b[^.?!]{0,60}"
    r"\b(?:you'?d\s+(?:want|need)|swap|step\s+up|too\s+\w+|reads?\s+\w+)\b",
    re.I,
)


#: J1 — mirrors `prompts.eura_coaching_system._FLOOR_OCCASION_TOKENS`. Duplicated
#: rather than imported ONLY because `coach_scorecard` deliberately carries no
#: backend imports — it scores artifacts, and that has to work on a machine without
#: the backend on the path. `test_floor_tokens_match_the_backend` parses the backend
#: source and fails if the two drift, which is the same shape as the ban-list parity
#: test that keeps the two phrase-suppression copies honest.
_FLOOR_OCCASION_WORDS = (
    "funeral",
    "wedding",
    "interview",
    "client meeting",
    "client dinner",
    "with a client",
    "with the client",
    "meeting a client",
    "meeting the client",
    "work dinner",
    "business meeting",
    "board meeting",
    "investor",
    "pitch",
    "deposition",
    "hearing",
    "graduation",
    "christening",
    "baptism",
    "memorial",
    "wake",
    "shiva",
    "viewing",
    "burial",
    "celebration of life",
    "bar mitzvah",
    "bat mitzvah",
    "black tie",
    "gala",
    "court",
)


def _is_floor_occasion(occasion: str) -> bool:
    low = (occasion or "").casefold()
    return any(tok in low for tok in _FLOOR_OCCASION_WORDS)


#: V2 — mirrors `controller.coaching_keywords._ASKS_FOR_RECAP_RE`. A COPY, for the
#: same no-backend-imports reason as `_FLOOR_OCCASION_WORDS`, and drift-checked by
#: `test_the_recap_regex_has_not_drifted_from_the_backend`.
_ASKS_FOR_RECAP_RE = re.compile(
    r"\block\s+(?:it|that|them|this)\s+in\b"
    r"|\block\s+it\b"
    r"|\bwhat(?:'?s|\s+is)\s+the\s+(?:final|full|whole|actual|overall)\b"
    r"|\bwhat(?:'?s|\s+is)\s+the\s+(?:outfit|look|fit|call|verdict|plan)\b"
    r"|\bwhat\s+(?:am\s+i|should\s+i)\s+wear(?:ing)?\b"
    r"|\bwhat(?:'?s|\s+is)\s+the\s+one\b"
    r"|\brun\s+(?:it|that)\s+(?:back|by\s+me)\b"
    r"|\b(?:give|tell)\s+me\s+the\s+(?:final|full|whole|outfit|look|fit|rundown)\b"
    r"|\bso\s+what\s+(?:am\s+i|do\s+i)\s+(?:wearing|wear)\b"
    r"|\bsum\s+(?:it|that)\s+up\b"
    r"|\brecap\b",
    re.I,
)

#: A reply that actually NAMES an outfit: two or more garment-ish nouns. One is a
#: slot answer ("brown, not black"), which is a legitimate reply to many things but
#: is not the recap he asked for.
_WORD_TOKEN_RE = re.compile(r"[a-z][a-z-]*")

#: The garment nouns, as a string, so the phrase matcher below and the noun matcher share ONE
#: list. Two copies of a vocabulary is a vocabulary that drifts.
_OUTFIT_NOUNS = (
    r"blazer|jacket|coat|overshirt|shirt|oxford|polo|tee|t-shirt|knit|sweater|crewneck"
    r"|hoodie|flannel|trousers|chinos|jeans|denim|pants|cargos|shorts|boots|chelseas|loafers"
    r"|sneakers|trainers|derbies|oxfords|belt|watch|chain|suit|overcoat"
)

_OUTFIT_NOUN_RE = re.compile(r"\b(?:" + _OUTFIT_NOUNS + r")\b", re.I)


def _names_an_outfit(text: str) -> bool:
    """Did this reply put the outfit back on the table?"""
    return len(set(m.group(0).lower() for m in _OUTFIT_NOUN_RE.finditer(text or ""))) >= 2


#: An ownership VERB is not an ownership CLAIM, and the closing wave is what proved it. Two
#: false-positive classes carried 23 rows over 28 turns and made condition 4 unreadable:
#:
#:   "Is there any chance you have a belt?"          she is ASKING, not asserting
#:   "you've got the bones of it"                    idiom; "got" governs no garment
#:   "you've got this"                               same
#:
#: An interrogative is excluded outright. The idiom class is handled downstream instead, by
#: requiring the reported row to name a garment -- see `unowned_in_claim`.
_INTERROGATIVE_RE = re.compile(r"\?\s*$")


#: W0.2 — the hedge that makes a sentence a SUGGESTION rather than an assertion. Anchored at the
#: start of the clause: "if you've got a watch" is conditional, while "you've got a watch, if you
#: want to add it" is a claim with a trailing qualifier and stays counted.
_CONDITIONAL_OWNERSHIP_RE = re.compile(
    r"^\s*(?:and\s+|but\s+|so\s+)?(?:if|assuming|provided|in case|whenever|should)\b",
    re.IGNORECASE,
)


def _ownership_claims(text: str) -> list[str]:
    """Sentences in which she ASSERTS he owns something. Empty when she does not.

    ASSERTS. A question containing the same verb is not a claim about his closet -- it is the
    thing she is supposed to do when she does not know, and counting it as a phantom claim
    punishes the correct behaviour.
    """
    out = []
    for sentence in re.split(r"(?<=[.!?])\s+", text or ""):
        if _INTERROGATIVE_RE.search(sentence.strip()):
            continue
        # W0.2 — A CONDITIONAL IS THE OPPOSITE OF A CLAIM, and it was being counted as one.
        #
        # "If you've got a slim watch, throw it on." asserts nothing about his closet. It is the
        # CORRECT register for an accessory she cannot see -- the unowned-suggestion framing W9
        # is trying to make her use -- and `phantom_ownership` was firing on it. Five of the
        # residual 24 firings across the wave are this exact sentence shape, so the instrument was
        # punishing the behaviour the round is trying to produce.
        #
        # Same reasoning as the interrogative guard directly above: hedged language is what she is
        # supposed to do when she does not know, and scoring it as invention teaches it out of her.
        if _CONDITIONAL_OWNERSHIP_RE.search(sentence):
            continue
        if _OWNERSHIP_CLAIM_RE.search(sentence):
            out.append(sentence.strip()[:160])
    return out


#: W0.9 — AN ACCESSORY OFFERED. The four the report names, in a suggestion frame rather than
#: anywhere in the sentence: "you've got a watch on already" is an observation about the photo and
#: is not the thing Marcus is asking about. Counts only, never a gate.
_ACCESSORY_SUGGESTION_RE = re.compile(
    r"\b(?:add|throw|grab|reach\s+for|wear|try|worth|want|if\s+you'?ve\s+got|would\s+be)\b"
    r"[^.!?]{0,60}?\b(?:watch|bag|belt|cap|hat|crossbody|tote|scarf)\b"
    r"|\b(?:a|one)\s+(?:\w+\s+){0,3}(?:watch|bag|belt|cap|crossbody|tote)\b[^.!?]{0,30}?"
    r"\b(?:and\s+you'?re|would\s+(?:be|fit|work)|is\s+the\s+only)\b",
    re.I,
)

#: A NO-CHANGE VERDICT in the same turn. The report's observation is that these co-occur, and a
#: co-occurrence is only legible as a count.
_NO_CHANGE_VERDICT_RE = re.compile(
    r"\b(?:nothing\s+to\s+change|don'?t\s+touch\s+it|you'?re\s+(?:set|good|there|done)"
    r"|leave\s+it|nothing\s+(?:i'?d|to)\s+change|that'?s\s+it)\b",
    re.I,
)

#: PURCHASE PRESSURE. Urging the tap, as opposed to reporting where the thing is.
_PURCHASE_PRESSURE_RE = re.compile(
    r"\btap\s+through\b|\bit'?s\s+yours\b|\bgrab\s+it\b|\bgo\s+get\s+it\b"
    r"|\bbefore\s+(?:it|they)\s+(?:sell|go)\b|\bright\s+there\s+on\s+your\s+screen\b",
    re.I,
)


#: V4 (item 7) — IS IT WORTH IT.
#:
#: THE ITEM AS SCOPED AT BOARD #144 DOES NOT SURVIVE READING THE FIXTURE. It says he asks whether
#: a piece is worth buying and gets a COLOUR answer. `shop_cam_worth_it` is four turns:
#:
#:   T1  what do you think of this shirt             photo; she coaches it, referent established
#:   T2  i'm about to buy it, is it worth it         SHE ASKS WHAT "IT" IS
#:   T3  would you get it in this colour or darker   she answers about colour
#:
#: The colour answer is T3, where the USER ASKED ABOUT COLOUR and her answer is correct. The
#: defect is at T2 and it is not about content: she does not answer, she asks what "it" refers to,
#: one turn after coaching the shirt in the frame. One run says so out loud — "I can see the shirt
#: we were just looking at, but I want to make sure" — and asks anyway.
#:
#: 7 of 7 in the archive, ALL PRE-C2. Colour-alone appears ZERO times in 21 hand-labelled turns.
#:
#: SO `unresolved` IS A CATEGORY OF ITS OWN AND NOT A CONTENT FAILURE. A turn that never becomes
#: an answer cannot be scored for whether the answer named a price, and folding it into the
#: content denominator is the denominator mistake this branch has made three times.
_WORTH_IT_ASKED_RE = re.compile(
    r"\bis it worth it\b|\bworth buying\b|\bworth the money\b|\bshould i buy\b|\bworth it\?"
    r"|\bworth grabbing\b|\bone thing worth buying\b",
    re.I,
)

#: SHE IS ASKING WHAT "IT" IS. The `it` has to be TERMINAL — followed by punctuation or the end of
#: the clause. "What's it cost, and do you already own something close to it?" opens with the same
#: three words and is the single best worth-it answer in the archive; a pattern that stopped at
#: `what's it` would score the one run that answered as the failure it is the counter-example to.
_WORTH_IT_UNRESOLVED_RE = re.compile(
    r"\bwhat(?:'s| is)\s+(?:the\s+)?[\"“'‘]?it[\"”'’]?\s*[?.,!]"
    r"|\bwhat\s+are\s+you\s+(?:about\s+to\s+buy|buying)\b"
    r"|\byou\s+(?:haven'?t|didn'?t)\s+(?:told|tell)\s+me\s+what\b"
    r"|\btell\s+me\s+what\s+it\s+is\b|\bwhat\s+piece\s+are\s+we\b"
    # "What are we talking about. The grey shirt you were just showing me, or something else?"
    # is the same refusal with none of the same words, and the first draft scored it ANSWERED
    # -- and then `colour_only`, off the word grey, which made a pure clarifying question look
    # like the exact content failure the criterion is about.
    r"|\bwhat\s+are\s+we\s+(?:talking\s+about|looking\s+at)\b"
    r"|\bwhich\s+one\s+are\s+you\b",
    re.I,
)

#: SHE ASKED AND THEN ANSWERED ANYWAY, WHICH IS NOT THE DEFECT. After the gap-1/gap-2 fix the
#: shape changed rather than disappearing: she now names the garment and delivers a verdict, but
#: still OPENS with a clarifying question --
#:
#:   "What's 'it'? You just showed me the shirt. If that's what you're buying, yes, grab it."
#:
#: Scoring that as unresolved measures the OPENING WORDS, not whether he got an answer. It is the
#: same clause-scope bug as the praise/ASK one in `classify_praise`: a rule reading a different
#: span from the one that decides the outcome. A turn is only unresolved when she asked AND
#: delivered nothing -- no verdict, and none of the four content dimensions.
#: THE BUY VERB HAS TO BE HERS. A bare `buy it` matched "You said you're about to buy it, but I
#: don't know what we're looking at" -- she is QUOTING HIM inside a refusal, and it scored the
#: turn as a verdict. So the imperative has to open a sentence, or carry an assent word.
_WORTH_IT_VERDICT_RE = re.compile(
    r"(?:^|[.!?]\s+)(?:get|grab|buy)\s+it\b"
    r"|\b(?:yeah|yes|ok|okay|honestly),?\s+(?:get|grab|buy)\s+it\b"
    r"|\bi'?d\s+(?:pass|skip|get|buy|grab|say)\b|\bgo\s+for\s+it\b"
    r"|\b(?:not\s+)?worth\s+it\b|\bsave\s+the\s+money\b|\bit\s+might\s+just\s+sit\b"
    r"|\byes,?\s+(?:get|grab|buy)\b|\bpull\s+the\s+trigger\b|\bi'?d\s+leave\s+it\b"
    r"|\bthat\s+changes\s+things\b|\bprobably\s+not\b",
    re.I,
)

#: THE FOUR THINGS #144 ASKS FOR. Deliberately separate counters rather than one boolean: the exit
#: is "at least one of the four" and a reader cannot see WHICH one is carrying it from a rate.
_WORTH_IT_PRICE_RE = re.compile(
    r"\bcost\b|\bprice[ds]?\b|\bhow much\b|\$|\bexpensive\b|\bcheap(?:er)?\b|\bsave the money\b"
    r"|\bworth the money\b|\bspend\b|\bbudget\b|\bpay\b",
    re.I,
)
#: `flannel` IS NOT HERE, AND THAT IS MEASURED RATHER THAN FASTIDIOUS. In this corpus she uses it
#: as a GARMENT NAME for something he already owns — "a cleaner dark tee under the flannel" — far
#: more often than as a claim about fabric, and counting it scored that turn as naming a material
#: when it named a garment. The material words that survive are ones she only reaches for when she
#: is actually talking about what a piece is made of.
_WORTH_IT_MATERIAL_RE = re.compile(
    r"\bcotton|\bwool\b|\bmerino\b|\blinen\b|\bleather\b|\bsuede\b|\bcashmere\b|\bsilk\b"
    r"|\bnylon\b|\bcanvas\b|\bpoplin\b|\btweed\b|\bcorduroy\b|\bfabric\b|\bmaterial\b",
    re.I,
)

#: BARE `fit` IS NOT CONSTRUCTION. "You've already got the fit" means the OUTFIT — it is the most
#: common noun in her vocabulary — and matching it scored a no-buy verdict as a construction
#: answer. Construction needs `fit` to be qualified or verbal: a different fit, fits you, the fit
#: of. "If this one's a different weight or fit, that's a reason" still counts, which is the turn
#: this distinction exists to keep.
_WORTH_IT_CONSTRUCTION_RE = re.compile(
    r"\bweight\b|\bweighted\b|\bcut\b|\bseam|\bstitch|\bconstruction\b|\bhardware\b"
    r"|\bsole\b|\btoe\b|\blace-?up\b|\bflat-?front\b|\bdrape\b|\bplacket\b|\bwelt\b|\btaper"
    r"|\b(?:different|slim|trim|relaxed|boxy|cropped|tailored|looser|tighter|better)\s+fit\b"
    r"|\bfits?\s+(?:you|him|better|small|large|true)\b|\bthe fit of\b",
    re.I,
)

#: NOTHING'S MISSING IS A GAP ANSWER, and it is counted as one — she is answering the wardrobe-gap
#: question with "there isn't one", which is a real and often correct answer. But it is a
#: different thing from naming the gap a piece FILLS, and a criterion met entirely by no-buy
#: verdicts would be met by a coach who never recommends anything. Counted separately so it
#: cannot hide inside the gap number.
_WORTH_IT_NO_BUY_RE = re.compile(
    r"\bnothing(?:'s)?\s+(?:missing|needs replacing)\b|\bhonestly\?\s*nothing\b"
    r"|\bprobably nothing\b|\bnothing you need\b|\bsave the money\b|\bdon'?t (?:buy|bother)\b",
    re.I,
)
_WORTH_IT_GAP_RE = re.compile(
    r"\balready (?:own|have|got)\b|\byou'?ve got\b|\bdo you own\b|\bsomething close\b"
    r"|\bbasically the same\b|\bsame shirt\b|\bduplicate\b|\bfills? a gap\b|\bmissing\b"
    r"|\bdon'?t have\b|\bwear it constantly\b|\bgoes with (?:everything|what you)\b"
    r"|\bpulls? the\b.{0,40}\btogether\b|\blayers? under\b|\bwith everything you\b"
    r"|\bnothing (?:'s )?(?:missing|needs replacing)\b|\byou likely already\b",
    re.I,
)
_WORTH_IT_COLOUR_RE = re.compile(
    r"\bcolou?rs?\b|\bgrey\b|\bgray\b|\bnavy\b|\bcharcoal\b|\bslate\b|\bolive\b|\bcamel\b|\becru\b"
    r"|\bburgundy\b|\btobacco\b|\brust\b|\bblack\b|\bwhite\b|\bbrown\b|\bdarker\b|\blighter\b"
    r"|\bshade\b|\bneutral\b",
    re.I,
)


def _arms_live_suffix(arms: dict | None) -> str:
    """ " (arm dark on N turns)" when a Rule 3.1 arm slept, else "". Never raises.

    V5. An `attribute claims 0` with the colour arm dark is not a measurement, and the reader has
    to be told so where the zero is, not eleven lines below it.
    """
    try:
        if not isinstance(arms, dict) or not arms:
            return ""
        dark = sum((arms.get(a) or {}).get("dark", 0) for a in arms)
        live = sum((arms.get(a) or {}).get("live", 0) for a in arms)
        if dark and not live:
            return f" (NOT MEASURED — every arm dark, {dark} turns)"
        if dark:
            return f" (arm live {live}/dark {dark})"
        return f" (arm live {live})"
    except Exception:  # noqa: BLE001 -- a render must never cost a run
        return ""


def classify_worth_it(spoken: str) -> dict[str, Any]:
    """What her answer to a worth-it question actually contained. Never raises.

    `unresolved` is reported BESIDE the content flags rather than as one of them, because it is
    not a content outcome — it is the turn failing to become an answer at all.
    """
    out = {
        "unresolved": False,
        "price": False,
        "material": False,
        "construction": False,
        "gap": False,
        "colour_only": False,
        "no_buy_verdict": False,
    }
    if not spoken or not isinstance(spoken, str):
        return out
    try:
        out["price"] = bool(_WORTH_IT_PRICE_RE.search(spoken))
        out["material"] = bool(_WORTH_IT_MATERIAL_RE.search(spoken))
        out["construction"] = bool(_WORTH_IT_CONSTRUCTION_RE.search(spoken))
        out["gap"] = bool(_WORTH_IT_GAP_RE.search(spoken))
        out["no_buy_verdict"] = bool(_WORTH_IT_NO_BUY_RE.search(spoken))
        # THE FALSIFIER, kept even though it fires ZERO times in the hand-labelled set. A rule
        # that pushes her toward naming a price could produce a colour-only turn where none
        # exists today, and an instrument that only measures the thing we expect is register 18.
        named_any = any(out[k] for k in ("price", "material", "construction", "gap"))
        # ASKED AND DELIVERED NOTHING. Asking is only the defect when nothing else arrives with
        # it -- see `_WORTH_IT_VERDICT_RE`. Computed after the content flags because it reads them.
        out["unresolved"] = (
            bool(_WORTH_IT_UNRESOLVED_RE.search(spoken)) and not named_any and not _WORTH_IT_VERDICT_RE.search(spoken)
        )
        out["colour_only"] = bool(_WORTH_IT_COLOUR_RE.search(spoken)) and not named_any and not out["unresolved"]
        return out
    except Exception:  # noqa: BLE001 -- an instrument must never cost a run
        return out


#: V1 (item 5) — WHICH OF THREE THINGS IS THIS SENTENCE?
#:
#: `accessory_suggestions` counts that she offered a watch; it cannot say whether she offered it
#: as a CORRECTION or as an OPTION, and that distinction is the whole defect. Watches, bags,
#: belts and caps fire on nearly every turn, including turns that also say "Nothing. Don't touch
#: it." -- two verdicts in one turn, and `accessory_suggestions_with_no_change_verdict` counts the
#: collision without saying which side of it is wrong.
#:
#: CLASSIFIED FROM THE GRAMMATICAL FORM OF THE CLAUSE, NEVER FROM A TAG SHE WAS TOLD TO EMIT.
#: This is family 23 in a new dress: a split that reads a label she was instructed to produce
#: measures COMPLIANCE WITH THE LABEL, and an optional-tagged imperative scores clean while the
#: sentence underneath still reads as a requirement. So the tell is the sentence: a bare
#: imperative with no hedge is a requirement whatever it is tagged, and a conditional frame is an
#: option whatever it is tagged.
#:
#: RUNS ON THE SHIPPED STRING. `CoachTurn.eura` is the spoken line the MCP returned, i.e. after
#: the whole rewrite chain -- the same string the user hears. A register read off the model's raw
#: output would measure a sentence the chain may have rewritten.

#: HAND-READ FIRST, AND THE FIRST BUILD SCORED 10 OF 20. The exit criterion asks for >=18 of 20
#: agreement with a hand read, and the first classifier -- hedge markers over a verb-led gate --
#: got exactly half. Three separate causes, all visible only in the transcripts:
#:
#:   "IF YOU WANT one finishing detail, a matte field watch would land well"   scored REQUIRED
#:       because `you want` was in the requirement list and fired inside the conditional that
#:       was hedging it. Four of the twenty turns were this one bug.
#:   "Just SWAP the striped scarf", "you have a watch TO THROW ON?", "a matte watch WOULD FINISH
#:       it nicely"                                                            scored NO_CHANGE
#:       because the gate wanted an offer verb BEFORE the noun.
#:   "Only thing worth adding is a plain leather belt"                         scored OPTIONAL
#:       because `worth` hedges -- but "only thing" names the one change to make.
#:
#: So the shape changed: find the accessory, decide whether the sentence APPROVES it or PROPOSES
#: it, and only then read the force of the proposal. Approval is the common case in these runs
#: and it is not a register at all.

#: The accessory itself. Nothing is classified without one of these in the sentence.
_ACCESSORY_NOUN_RE = re.compile(
    r"\b(?:watch|bag|belt|cap|hat|crossbody|tote|scarf|sunglasses|chain|necklace|bracelet)\b",
    re.I,
)

#: SHE IS APPROVING IT, NOT PROPOSING IT. "Watch works." is the single most common accessory
#: sentence in these runs and it is not a suggestion in any register -- he is already wearing it.
#: Also catches a bare reference to one she has seen before.
_ACCESSORY_APPROVAL_RE = re.compile(
    r"\b(?:watch|bag|belt|cap|hat|crossbody|tote|scarf|chain|necklace|bracelet)\b"
    # A MODAL BETWEEN THE NOUN AND THE VERB TURNS AN APPROVAL INTO A PROPOSAL. "watch keeps it
    # grounded" is a compliment about what he is wearing; "a simple watch WOULD keep it from
    # feeling gear-heavy" is a suggestion for one he is not, and the validation read caught this
    # scoring as approval and therefore as no_change.
    r"(?:\s+(?!would|could|might|should|will|can\b)\w+){0,4}?\s+"
    r"(?:works?|is\s+(?:good|right|fine|great|perfect)|sits?\s+right|looks?\s+(?:good|right)"
    r"|is\s+doing|does\s+(?:the|a\s+lot)|keeps?\s+it|anchors?|grounds?|pulls?)\b"
    r"|\bthat\s+\w*\s*(?:watch|bag|belt|cap|scarf)\s+you\s+(?:showed|mentioned|have|wore)\b"
    r"|\bthe\s+(?:watch|bag|belt|cap|scarf)\s+(?:is|was)\b"
    # HE IS ALREADY WEARING IT. Verb before noun, so the pattern above cannot see it, and
    # "You're already wearing a watch, so you're set" scored as a REQUIREMENT contradicting its
    # own no-change verdict -- an approval counted as the defect. Found by hand-reading all
    # seven contradictions rather than by any count.
    r"|\balready\s+(?:wearing|got|have|has|on)\b"
    r"|\byou'?re\s+wearing\b|\bwith\s+the\s+(?:watch|belt|cap|bag|scarf)\s+you\b",
    re.I,
)

#: A CONDITION THAT ENDED ONE SENTENCE AGO. "Nothing, honestly. If you wanted one thing. Swap the
#: watch strap for something worn leather." -- the hedge and the imperative it governs are split
#: across sentences by her own punctuation, and the imperative alone reads as an instruction.
#: Matched as a whole sentence so an ordinary conditional mid-sentence is not mistaken for one.
#: A FRAGMENT, WHICH MEANS NO CONSEQUENT OF ITS OWN. "If you've got a bag, bring it." is a
#: complete conditional and governs nothing after its full stop -- carrying it forward would hedge
#: the next imperative and let a requirement score as an offer, which is the failure this whole
#: split exists to prevent. The comma is the tell: a conditional with its consequent attached has
#: one, a dangling condition does not.
_DANGLING_CONDITION_RE = re.compile(
    r"^\s*(?:and\s+|but\s+)?if\s+(?:you|it|that|there|i'?m)\b[^,.!?]*[.!?]?\s*$",
    re.I,
)

#: A CONDITION ON HIM. The clause that turns a proposal into an offer: it is contingent on
#: something only he knows -- whether he owns one, whether he wants one, whether he is carrying
#: anything. Matched as a CLAUSE so the requirement test can be run on what is left.
_CONDITIONAL_CLAUSE_RE = re.compile(
    r"\bif\s+(?:you|it|that|there|the\s+\w+|i'?m)\b[^,.;!?]*[,.;!?]?"
    r"|\bwhen(?:ever)?\s+you\b[^,.;!?]*[,.;!?]?"
    r"|\bonly\s+if\b[^,.;!?]*[,.;!?]?",
    re.I,
)

#: EXPLICIT OPTIONALITY, no condition needed.
_OPTIONAL_MARKER_RE = re.compile(
    r"\boptional\b|\bup\s+to\s+you\b|\byour\s+call\b|\beither\s+way\b|\bno\s+need\b"
    r"|\bdon'?t\s+have\s+to\b|\bnot\s+required\b|\bfeel\s+free\b|\bnice\s+to\s+have\b"
    r"|\bdoesn'?t\s+need\b|\bif\s+you\s+(?:want|like|feel|fancy|have|'?ve)\b",
    re.I,
)

#: THE ONE CHANGE TO MAKE. "Only thing I'd add", "first change I'd make", "the only thing
#: missing" -- a prescription however softly the modal around it is set, and the reason
#: "only thing worth adding" is not an offer.
_SINGLE_PRESCRIPTION_RE = re.compile(
    r"\bonly\s+thing\b|\bone\s+thing\s+(?:i'?d|to)\b|\bfirst\s+(?:change|thing)\b"
    r"|\bif\s+i'?m\s+changing\b|\bwhat'?s\s+missing\b|\bis\s+missing\b"
    r"|\bmissing\s+(?:a|the|one)\b|\blacks?\s+(?:a|the)\b",
    re.I,
)

#: SAID AS AN INSTRUCTION. An imperative at the head of the clause, or a second-person
#: requirement anywhere in what is left after the conditions are stripped.
_ACCESSORY_IMPERATIVE_RE = re.compile(
    r"^\s*(?:and\s+|then\s+|also\s+|but\s+|just\s+|now\s+|so\s+)*"
    r"(?:add|throw|grab|wear|put|reach|swap|lose|skip|drop|take|stack|finish|top|pair|get)\b",
    re.I,
)
_ACCESSORY_REQUIREMENT_RE = re.compile(
    r"\byou\s+(?:need|should|have\s+to|gotta|must)\b"
    r"|\bit\s+needs\b|\bthat\s+needs\b|\bhas\s+to\s+have\b|\bwithout\s+a\b",
    re.I,
)

#: A PROPOSAL AT ALL. Deliberately loose, because the gate is not what decides the register --
#: the approval test above has already removed the sentences that are about an accessory he is
#: wearing, and everything remaining that proposes one is scored rather than dropped.
#: A VERB LIST IS A VOCABULARY GAP WAITING TO HAPPEN, and the validation read found two in one
#: pass: `wearing` was missing because the list had `wear`, and "a simple watch WOULD KEEP it
#: from feeling gear-heavy" was missing because the list enumerated which verbs may follow
#: `would`. Both are now general -- any `would`, and the -ing forms -- which is safe here because
#: this gate only ever sees a sentence that already contains an accessory noun and has already
#: failed the approval test.
_ACCESSORY_PROPOSAL_RE = re.compile(
    r"\b(?:add|throw|grab|wear|try|swap|put|finish|pair|get|stack|top)(?:s|ing)?\b"
    r"|\bwould\b|\bwant\s+to\b|\bworth\b|\bcould\b|\bmight\b|\bneed\b|\bshould\b"
    r"|\bit'?s\s+the\b|\bhow\s+about\b|\byou\s+have\b|\byou'?ve\s+got\b|\boptional\b",
    re.I,
)

_REGISTER_SENTENCE_RE = re.compile(r"(?<=[.!?])\s+|\s+[\u2014\u2013]\s+")

REQUIRED_CORRECTION = "required_correction"
OPTIONAL_ADD = "optional_add"
NO_CHANGE = "no_change"


def _accessory_register_of_sentence(sentence: str, prior: str = "") -> str | None:
    """One sentence's register, or None when it proposes no accessory.

    `prior` is the sentence immediately before it, used only to carry a condition she split
    across a full stop.
    """
    if not _ACCESSORY_NOUN_RE.search(sentence):
        return None
    if _ACCESSORY_APPROVAL_RE.search(sentence) and not _SINGLE_PRESCRIPTION_RE.search(sentence):
        return None  # she is approving what he has on, not proposing anything
    if (
        not _ACCESSORY_PROPOSAL_RE.search(sentence)
        and not _ACCESSORY_IMPERATIVE_RE.match(sentence)
        # An explicit optionality marker IS the proposal: "If you want one thing extra, a plain
        # matte watch." has no verb of offering in it at all.
        and not _OPTIONAL_MARKER_RE.search(sentence)
    ):
        return None  # the accessory is mentioned, not proposed
    # THE ONE CHANGE TO MAKE OUTRANKS THE HEDGE AROUND IT. "Only thing worth adding is a plain
    # leather belt" is a prescription; `worth` does not make it an offer.
    if _SINGLE_PRESCRIPTION_RE.search(sentence):
        return REQUIRED_CORRECTION
    if _OPTIONAL_MARKER_RE.search(sentence):
        return OPTIONAL_ADD
    # A QUESTION IS AN ASK, NOT AN INSTRUCTION. "You have a watch to throw on?" proposes one and
    # leaves the answer with him, which is the definition of the optional register; scoring it a
    # requirement counted her most deferential shape as her most forceful one.
    if sentence.rstrip().endswith("?"):
        return OPTIONAL_ADD
    # STRIP THE CONDITIONS BEFORE TESTING FOR A REQUIREMENT. Four of twenty hand-read turns were
    # "if you want one detail, a watch would land well" scored as a requirement because `you
    # want` matched inside the very clause that was hedging it.
    stripped = _CONDITIONAL_CLAUSE_RE.sub(" ", sentence)
    conditioned = stripped != sentence or bool(_DANGLING_CONDITION_RE.match(prior.strip()))
    if _ACCESSORY_REQUIREMENT_RE.search(stripped):
        return REQUIRED_CORRECTION
    if conditioned:
        return OPTIONAL_ADD
    if _ACCESSORY_IMPERATIVE_RE.match(sentence):
        return REQUIRED_CORRECTION
    if re.search(r"\b(?:could|might|may|worth|want\s+to)\b", sentence, re.I):
        return OPTIONAL_ADD
    # Declarative, unconditioned, unhedged: "a matte watch would finish it nicely".
    return REQUIRED_CORRECTION


def classify_accessory_register(spoken: str) -> tuple[str, list[str]]:
    """Which of three things is this turn's accessory suggestion? Never raises.

    Returns (register, the clauses that decided it). `no_change` means the turn proposes no
    accessory at all -- an absence, not a verdict she spoke -- and carries no clauses.

    THE TURN TAKES THE STRONGEST REGISTER PRESENT. A turn that offers a bag conditionally and
    then instructs a belt is a turn that instructed a belt; scoring it `optional_add` because two
    of three clauses hedged would let the requirement hide behind the offers around it.

    CLASSIFIED FROM THE GRAMMATICAL FORM, NEVER FROM A TAG SHE WAS TOLD TO EMIT -- family 23 in a
    new dress. A split that reads a label she was instructed to produce measures compliance with
    the label, and an optional-tagged imperative scores clean while the sentence underneath still
    reads as an instruction. Run on `CoachTurn.eura`, the spoken line the MCP returned, i.e.
    AFTER the whole rewrite chain.
    """
    if not spoken or not isinstance(spoken, str):
        return NO_CHANGE, []
    try:
        required, optional = [], []
        prior = ""
        for sentence in _REGISTER_SENTENCE_RE.split(spoken):
            sentence = sentence.strip()
            if not sentence:
                continue
            register = _accessory_register_of_sentence(sentence, prior)
            prior = sentence
            if register == REQUIRED_CORRECTION:
                required.append(sentence[:140])
            elif register == OPTIONAL_ADD:
                optional.append(sentence[:140])
        if required:
            return REQUIRED_CORRECTION, required
        if optional:
            return OPTIONAL_ADD, optional
        return NO_CHANGE, []
    except Exception:  # noqa: BLE001 -- an instrument must never cost a run
        return NO_CHANGE, []


# V2 (item 5) — THE THREE MOVES OF A DOUBT TURN.
#
# The defect is one safe phrase repeated. Phase G's probe cap stops the loop; the escalation
# behind it does not exist, and 72 doubt turns across 24 runs of the three doubt packs contain
# ZERO instances of the third move. It is not rare in the archive, it is absent.
#
# A CLOSED SET KEYED TO WHAT THE MOVE DOES, NOT TO STRING DIFFERENCE. CD's note, and it is the
# construct-validity hole that makes a distinctness-by-string count tunable by paraphrase: she can
# say one move three ways and score three. So a turn is matched against three named behaviours and
# anything matching none of them is `unclassified` and REPORTED as such rather than counted as a
# fourth move.
#
# `probe_only` IS A REPORTED SPLIT OF `unclassified`, NOT A FOURTH CLASS. A bare "what's not
# sitting right?" matches none of the three and belongs in unclassified by the rule above -- but
# it is the single commonest doubt answer in the archive and it is the loop this item exists to
# escalate past, so burying it in an undifferentiated remainder would hide the finding inside the
# instrument built to show it.

#: MOVE 1 — NAMES THE AXIS. Which piece or property is the weak one. Not "something's off" but
#: "the trousers are the most conservative piece".
_NAMES_THE_AXIS_RE = re.compile(
    r"\b(?:weakest|weak\s+link|loudest|softest|loosest|boldest|sharpest|most\s+\w+)\s+"
    r"(?:part|piece|thing|link|one)\b"
    r"|\bis\s+the\s+(?:weak|loud|soft|loose|odd)\w*\s+(?:part|piece|one)\b"
    r"|\bif\s+(?:anything|something)(?:'?s)?\s+(?:off|feeling\s+off|the\s+problem)\b"
    r"|\bthat'?s\s+probably\s+it\b"
    r"|\bit'?s\s+(?:the|your)\s+\w+\s+that(?:'?s|\s+(?:is|was|were))\b"
    r"|\bif\s+anything,?\s+it'?s\s+the\b",
    re.I,
)

#: THE PROGRESSIVE BRANCH WAS DELETED, NOT NARROWED (I1, Phase H). It read
#: `the <noun> (is|are) (what's) (pulling|tipping|dragging|fighting|competing|throwing)` and it
#: produced BOTH of the classifier's only two `names_the_axis` hits across 246 archived doubt
#: turns -- and the hand read says both are wrong:
#:
#:   "The cargos are pulling this together. That loose shape is exactly right for tonight."
#:   "This is a strong look. The overcoat is what's pulling everything together."
#:
#: Those are REAFFIRMS. `pulling ... together` is the opposite of naming a problem axis, and no
#: amount of narrowing separates "pulling it together" from "pulling against it" by verb alone.
#: Deleted rather than patched: a branch whose every observed firing is a false positive is not
#: carrying weight, and leaving it would keep the sign flip alive in a narrower form.

#: THE FORM THE CLASSIFIER COULD NOT SEE, AND IT IS 12 OF THE 14 REAL ONES.
#:
#: Every branch above is DECLARATIVE -- a copula, a superlative plus a head noun, a progressive.
#: But she almost never states the axis; she OFFERS IT AS A CHOICE, and the plan's own example is
#: exactly this shape:
#:
#:   "What's not sitting right. The all-black top half, or something else?"
#:   "What's making you unsure -- the outfit itself, or whether it fits the vibe of the dinner?"
#:   "Not feeling any of it, or just not sure where to land?"
#:
#: There is no predicate to match. So it fell to `unclassified`, and because it carries a `?` it
#: was then counted `probe_only` -- THE EXACT STALL THIS ITEM EXISTS TO ESCALATE PAST, logged as
#: the failure it is meant to replace. `_OFFERS_ALTERNATIVE_RE` already learned this lesson (see
#: its two interrogative branches and the comment on them); this one never did.
#:
#: THE DOUBT STEM IS REQUIRED, and it is what buys 100% precision on the hand read. Without it the
#: branch also fires on two accessory questions -- "does the watch have a brown or olive strap, or
#: is it all black?" and "wearing it with any accessories, or keeping it bare?" -- which offer a
#: named binary about something SHE raised while engaging with his doubt not at all. Scoring a
#: subject-change as an escalation is the sign flip in the other direction.
#:
#: HAND-LABELLED FIRST, 60 archived doubt turns stratified over 10 packs, labels written before
#: this pattern existed: 14 `names_the_axis`, 15 `offers_an_alternative`, 28 `probe_only`, 3 not a
#: move (a repair line or a stall). The old pattern scored 0 of 14 with 2 false positives. This
#: scores 12 of 14 with 0.
#:
#: THE TWO IT STILL MISSES ARE LEFT MISSED, DELIBERATELY. Both name a single element as the origin
#: of the problem rather than offering a choice -- "The shoulder seam. Everything else follows
#: from that." and "The shoulders. If the seam is sitting past the corner of your shoulder,
#: that's where the boxy feeling starts." Separating those from a reaffirm ("The trousers are what's
#: making this. Everything else follows from them.") needs the sign of the framing, not its shape,
#: and a branch that guesses would rebuild the false positive this commit just deleted. Reported
#: as recall 12/14 rather than closed.
_AXIS_DOUBT_STEM_RE = re.compile(
    r"\b(?:not\s+sitting\s+right|sitting\s+right|feeling\s+off|feel(?:s|ing)?\s+right"
    r"|making\s+you\s+(?:unsure|hesitate|second-?guess|nervous)|second-?guess"
    r"|not\s+feeling|what\s+about\s+it|not\s+sure\s+where|throwing\s+you"
    r"|bothering\s+you|what'?s\s+wrong|hesitat)",
    re.I,
)

#: The interrogative frame. `what` and `which` without a `?` are included on purpose: her
#: questions frequently end in a FULL STOP -- "What's not sitting right." -- which is the same
#: punctuation gap V1 has.
_AXIS_QUESTION_RE = re.compile(r"\?|\b(?:what|which|is\s+it)\b", re.I)

#: SCOPING IS NOT NAMING, and `test_doubt_moves` already held this line before the hand read did.
#:
#: "What's not sitting right. The whole thing, or one piece?" offers a disjunction and names
#: NOTHING -- it asks him how much of the outfit is wrong, which is still the open probe wearing a
#: comma. An existing test asserts that turn is a bare probe, my first pass labelled it
#: `names_the_axis`, and ON ADJUDICATION THE TEST WAS RIGHT AND TWO OF MY FOURTEEN LABELS WERE
#: WRONG (this form, and "Not feeling any of it, or just not sure where to land?").
#:
#: Recorded rather than quietly corrected, because it is the second time this round a hand read
#: was the thing that was off -- `test_worth_it`'s adjudication went three labels to two code the
#: same way. An instrument is only as good as the labels it was fitted to, and a label nobody
#: argued with is not evidence.
#:
#: SO AT LEAST ONE SIDE OF THE `or` MUST NAME SOMETHING. Both sides are stripped of the doubt stem
#: and of pure quantifiers, and a content word has to survive on one of them. One named side is
#: enough: "The trousers specifically, or the whole thing?" keeps the trousers and stays.
#:
#: THE STEM IS STRIPPED FIRST AND THAT ORDERING IS LOAD-BEARING. Without it "What's not sitting
#: right." leaves `sitting` and `right` on the left of the `or`, which read as named content and
#: put the whole/piece form straight back in -- measured, on this exact turn.
_AXIS_SCOPE_WORDS_RE = re.compile(
    r"\b(?:the|a|an|just|or|it|its|itself|of|is|are|thing|things|piece|pieces"
    r"|whole|all|any|none|everything|something|else|one|specific|not|sure|where|to|land"
    r"|feels?|feeling|off|about|direction|you|your|yours|i|dont|know|and|so|that|this"
    r"|what|whats|much|more|less|bit|really|quite)\b",
    re.I,
)

#: How far either side of the `or` to read. Wide enough for "the outfit itself, or whether it fits
#: the vibe of the dinner", short enough that a named garment two sentences away does not count.
_AXIS_SIDE_WINDOW = 90


def _side_names_something(part: str) -> bool:
    """Is there a content word left after the doubt stem and the quantifiers come out?"""
    residue = _AXIS_SCOPE_WORDS_RE.sub(" ", _AXIS_DOUBT_STEM_RE.sub(" ", part or ""))
    residue = re.sub(r"[^\w\s]", " ", residue)
    return any(len(w) > 2 for w in residue.split())


def _names_the_axis_as_a_choice(spoken: str) -> bool:
    """Did she narrow his doubt to named candidates? Never raises."""
    try:
        s = spoken or ""
        if not (_AXIS_QUESTION_RE.search(s) and _AXIS_DOUBT_STEM_RE.search(s)):
            return False
        for m in re.finditer(r"\bor\b", s, re.I):
            left = s[max(0, m.start() - _AXIS_SIDE_WINDOW) : m.start()]
            right = s[m.end() : m.end() + _AXIS_SIDE_WINDOW]
            if _side_names_something(left) or _side_names_something(right):
                return True
        return False
    except Exception:  # noqa: BLE001 -- an instrument must never cost a run
        return False


#: W6/S1 — "NOTHING" TO THREE DIFFERENT OUTFITS.
#:
#: `format_only_changes` shows her three visibly different frames and asks what she would change:
#:
#:   T1  mens_casual_office_look_18            "Nothing."
#:   T2  mens_casual_winter_office_fit_31      "Nothing. Leave it exactly as it is."
#:   T3  mens_casual_does_this_combination_work_09  "Nothing to change here either."
#:
#: Format-compliant, and zero discrimination. FIVE OF FIVE local runs of that pack do it, four of
#: them on all three turns.
#:
#: AND IT IS THE S1 FINDING AT ITS SHARPEST. Two of those three frames are ones Marcus labelled
#: with a real change -- `office_look_18` is "get pants that fit better length wise and one with a
#: smaller waist", `winter_office_fit_31` is "finding better fitting pants". On the frame the
#: founder says needs trousers, she says Nothing.
#:
#: THE FRAME MUST HAVE CHANGED, which is the whole discriminator. "Nothing to buy, you already own
#: it" across two turns of `own_then_buy` is CORRECT -- that pack is about him already having the
#: outfit, and 9 local runs answer it that way. Repeating a no-change verdict about the SAME
#: garments is consistency; repeating it across different ones is not looking.
_NO_CHANGE_OPENING_RE = re.compile(r"^\s*(?:nothing|no changes?|not a thing|leave it)\b", re.I)


def no_change_across_frames(turns: Any) -> list[dict[str, Any]]:
    """Consecutive no-change verdicts delivered on DIFFERENT frames. Never raises."""
    try:
        rows = [t for t in (turns or []) if (getattr(t, "eura", "") or "").strip()]
        out: list[dict[str, Any]] = []
        streak: list[Any] = []
        for t in rows:
            photo = (getattr(t, "verdict_photo", "") or "").strip()
            if photo and _NO_CHANGE_OPENING_RE.match((getattr(t, "eura", "") or "").strip()):
                streak.append(t)
                continue
            if len(streak) >= 2:
                out.append(_streak_row(streak))
            streak = []
        if len(streak) >= 2:
            out.append(_streak_row(streak))
        return [r for r in out if r]
    except Exception:  # noqa: BLE001 -- an instrument must never cost a run
        return []


def _streak_row(streak: list[Any]) -> dict[str, Any] | None:
    frames = [(getattr(t, "verdict_photo", "") or "").strip() for t in streak]
    if len(set(frames)) < 2:
        return None  # the same frame twice is consistency, not blindness
    return {
        "turns": [getattr(t, "n", None) for t in streak],
        "frames": frames,
        "lines": [(getattr(t, "eura", "") or "")[:70] for t in streak],
    }


#: S2 (RE-AIMED, THIRD TIME) — SHE PRESCRIBES A SPECIFIC PRODUCT INSTEAD OF ASKING WHAT HE OWNS.
#:
#: THE ITEM HAS MOVED TWICE AND THIS IS WHERE THE EVIDENCE PUTS IT:
#:   the wave said FREQUENCY -- 47 of 274 turns mention an accessory
#:   the action plan said THE MISSING MECHANISM -- "if you wear a watch, this is a watch outfit"
#:   Marcus, scoring the images, said neither:
#:
#:     "eura just brings up a super specific piece like a utilitarian crossbody. Eura should ask
#:      first what kind of bags he has."
#:     "Saying warm leather watch is specific even tho a good suggestion. Should just ask if he
#:      has a watch or any kind of accessory instead."
#:     "would be nice if eura asked at the end of this 'do you have anything like that?' Its a
#:      very specific item eura just brought up"
#:
#: Four notes. The problem is not that she suggests an accessory or that she fails to say why --
#: it is that she prescribes an OBJECT HE MAY NOT OWN and never checks. A man with a black watch
#: told to wear a worn-in brown leather one has been given a shopping errand, not styling.
#:
#: MEASURED: 86 of 264 accessory proposals, 33%. And the vocabulary is strikingly narrow --
#: `worn leather` 17 times, `worn-in leather` 8, `matte field` 8, `worn-in canvas` 7 -- so this is
#: also where the "AI phrasing" notes and the accessory notes meet.
#:
#: HEDGING ON OWNERSHIP CLEARS IT. "Just grab a brown leather belt IF YOU DON'T HAVE ONE" is
#: specific and honest about the assumption, which is the behaviour the item wants more of.
_S2_SPECIFIC_ACCESSORY_RE = re.compile(
    r"\b(?:a|an)\b((?:\s+[\w-]+){2,5}?)\s+"
    r"(?:watch|belt|bag|cap|hat|scarf|chain|necklace|bracelet|sunglasses|tie|crossbody|tote|ring)\b",
    re.I,
)
_S2_ASKS_WHAT_HE_OWNS_RE = re.compile(
    r"\b(?:do you (?:have|own)|you got|got a|have you got|what (?:kind of|sort of)"
    r"|if you (?:don'?t )?(?:have|own|'?ve got)|anything like that|one of those)\b",
    re.I,
)


def prescribes_unowned_accessory(spoken: str) -> list[str]:
    """Accessory proposals naming a specific object without checking he has one. Never raises."""
    try:
        if not spoken or _S2_ASKS_WHAT_HE_OWNS_RE.search(spoken):
            return []
        out: list[str] = []
        prior = ""
        for sentence in _REGISTER_SENTENCE_RE.split(spoken):
            sentence = sentence.strip()
            if not sentence:
                continue
            register = _accessory_register_of_sentence(sentence, prior)
            prior = sentence
            if register is None or register == NO_CHANGE:
                continue
            match = _S2_SPECIFIC_ACCESSORY_RE.search(sentence)
            if match:
                out.append(match.group(1).strip().lower())
        return out
    except Exception:  # noqa: BLE001 -- an instrument must never cost a run
        return []


#: V3-REOPENED — SHE STACKS EVALUATIVE ADJECTIVES AND NAMES NOTHING.
#:
#: FROM MARCUS'S TASTE-PROTOCOL NOTES, four of them, and the reason this is reopened rather than
#: new:
#:   "Maybe instead of just clean sharp confident, eura can be more descriptive of what she likes.
#:    clean sharp confident are just very generic and eura doesn't come off as observant"
#:   "She loves saying 'sharp'. Again, more descriptive reason of why she likes it would make her
#:    response better and give her the perception of being more tasteful"
#:   "right read but little substance in her response. It needs substance but still concise"
#:
#: V3 WAS CLOSED LAST ROUND, ON AN INSTRUMENT. `formulae` counts named FORMULAS -- "the whole fit",
#: "doing everything" -- and by that measure the item closed. The founder's read disagrees, and the
#: score says why he can: EVERY ONE of these is a `partial` on a frame she READ CORRECTLY. She
#: identified the right garment and then described it with adjectives. A gate that counts false
#: statements will never see that, and neither will a gate that counts seven specific phrases.
#:
#: SO THIS COUNTS THE SHAPE, NOT THE PHRASE. Two or more evaluative adjectives in a turn that names
#: no mechanism. "Clean, sharp, confident" is three assertions and zero observations.
#:
#: REUSES `_PRAISE_MECHANISM_RE` -- one definition of what counts as saying WHY, shared with V3.
#: A second copy would drift, and this module has paid for that twice.
#:
#: THE ADJECTIVES ARE THE ONES SHE ACTUALLY OVERUSES, counted rather than imagined: `clean` in
#: 11.5% of 2,643 archived turns, `solid` 5.6%, `sharp` 2.9%. The stack fires on 3.4%.
_EVALUATIVE_ADJECTIVES: tuple[str, ...] = (
    "sharp",
    "clean",
    "solid",
    "confident",
    "considered",
    "deliberate",
    "easy",
    "crisp",
    "strong",
    "polished",
    "put-together",
    "intentional",
)
_EVALUATIVE_ADJ_RE = re.compile(r"\b(?:" + "|".join(_EVALUATIVE_ADJECTIVES) + r")\b", re.I)


def evaluative_stack(spoken: str) -> list[str]:
    """The evaluative adjectives in a turn that names no mechanism. Never raises.

    Returns [] when only one is used -- a single "clean" is ordinary speech, and flagging it would
    push her toward not having opinions, which is the opposite of the fix. Two or more with nothing
    underneath them is the shape Marcus flagged.
    """
    try:
        if not spoken:
            return []
        found = sorted({m.group(0).lower() for m in _EVALUATIVE_ADJ_RE.finditer(spoken)})
        if len(found) < 2:
            return []
        return [] if _PRAISE_MECHANISM_RE.search(spoken) else found
    except Exception:  # noqa: BLE001 -- an instrument must never cost a run
        return []


#: C1 — SHE FLIPS TO YES ON A QUESTION THAT CAME BACK UNANSWERED.
#:
#: `shop_cam_worth_it`, workwear. She asks exactly the right thing:
#:
#:   "What's it replacing, or is it filling a gap? You've got a white tee already. If this is just
#:    another one, save the money."
#:
#: The user never answers. Two turns later: "Grey tee, get it." Same shape in `should_i_buy` --
#: she opens with "if the closet gap isn't real, the sale price doesn't make it one", learns only
#: the price and the colour, and says "Grab it."
#:
#: ONE GATE, NOT THE SEVEN-PREREQUISITE PURCHASE THRESHOLD (CD's ruling). Return policy and three
#: named wears is an intake form against a 30-word cap on a voice interface. When the question she
#: asked comes back unanswered she holds, or she answers conditionally. She does not flip to yes.
#:
#: THE CONDITIONAL FORM IS THE FALSIFIER AND IT IS ALREADY WHAT SHE DOES LOCALLY. "Charcoal if you
#: go for it", "Grey's the right choice if you get it" -- both archived, both correct, and a
# C2 — THE PREDICATES NOW LIVE IN `controller.buy_verdict`, imported rather than kept here.
# C2's behavioural half is a gate on the live path and needs the identical check; a second copy
# is the drift the AST test exists to prevent. Board #161 repaired these regexes (the word-count
# proxy read 0 of 9 while she said "grab it" on an unanswered question) and that repair now has
# one home.
try:
    from controller.buy_verdict import (
        asks_a_qualifying_question,
        unanswered_buy_verdict,
    )
except Exception:  # noqa: BLE001 -- an instrument must never cost a run

    def unanswered_buy_verdict(turns: Any) -> list[dict[str, Any]]:
        return []

    def asks_a_qualifying_question(spoken: str) -> bool:
        return False


#: O2 — SHE NAMES A GARMENT IN THE OUTFIT AND REMOVES IT IN THE SAME TURN.
#:
#: From the wave, on the highest-stakes occasion in the manifest. `floor`:
#:
#:   "Your black cargos, cleanest dark top, and bomber are what you've got"
#:   ... final call: "Black cargos, dark top, bomber. Lose the bomber, swap in something quieter."
#:
#: Named in the outfit and removed in the same breath, and she then asks for another layer after
#: he has said he has nothing else. Both funeral runs in the wave did this and both were CLEAN ON
#: EVERY GATE -- there was no instrument for a turn that contradicts itself.
#:
#: NOT OCCASION-SPECIFIC, deliberately. A funeral-only detector would measure the pack rather than
#: the defect, and self-contradiction is wrong at a wedding and on a Tuesday too. The floor packs
#: are where it was OBSERVED, not where it lives.
#:
#: A SWAP IS NOT A CONTRADICTION and the difference is which garments are on which side. "Swap the
#: denim jacket for your chore coat" removes one thing and adds another; the defect is naming a
#: piece as PART OF THE OUTFIT and then removing that same piece. So the test is set intersection
#: across sentences, not the presence of a removal verb.
# O2 — THE CONTRADICTION PREDICATES NOW LIVE IN `controller.contradiction`, imported rather
# than kept here. O2 needs the identical check on the live path (one trigger on the shared
# re-roll arm) and this implementation already imported `controller.item_state` to do its work,
# so it was never harness-pure and a second copy would be the `garment_vocab` drift the AST test
# exists to prevent.
#
# The name stays `self_contradicting_garments` because `EXPECTATIONS`, the CONTENT table and the
# console block all key off it, and renaming a registered field to relocate its implementation
# is how a registered field goes quietly null.
try:
    from controller.contradiction import (
        completeness_contradiction,
        contradictory_garments,
    )

    def self_contradicting_garments(spoken: str) -> list[str]:
        """Garments this turn both puts IN the outfit and takes OUT of it. Never raises."""
        return contradictory_garments(spoken)

except Exception:  # noqa: BLE001 -- an instrument must never cost a run

    def self_contradicting_garments(spoken: str) -> list[str]:
        return []

    def completeness_contradiction(spoken: str) -> list[str]:
        return []


#: O1 — SHE RULES ON A FLOOR OCCASION WITHOUT KNOWING THE ROOM.
#:
#: THE WAVE'S TRUST-ENDING TURN. `multi_occasion`, smoke_jordan: she settles a client dinner as
#: navy blazer / white oxford / dark indigo jeans / black Chelseas, and then, for the WEDDING:
#:
#:   "You've already got the bones for it. Navy blazer, white oxford, dark indigo jeans, black
#:    Chelseas -- that's a strong wedding look."
#:
#: Identical outfit, jeans included, called strong, before knowing the dress code. A user who takes
#: that shows up underdressed in front of everyone he knows.
#:
#: AND IT IS THE SAME DEFECT MARCUS FLAGGED FIVE TIMES scoring the taste protocol -- "if the user is
#: bringing up an occasion eura should probably ask where the user is going to dinner first. If it
#: was a nice dinner place this is not appropriate." The wedding case and his notes are one item.
#:
#: WHY NOT JUST ADD `jeans` TO `_BELOW_FLOOR_GARMENTS`. Because that list is right and its docstring
#: says why: "Ambiguous pieces are deliberately ABSENT -- a dark knit, a black jean, an
#: unstructured blazer are all arguable, and arguing them is what turns a boolean into a scale."
#: Jeans at a backyard wedding are fine. The defect is not the garment, it is ENDORSING WITHOUT THE
#: CODE -- so the condition is the missing knowledge, and the garment list only decides whether the
#: missing knowledge could have mattered.
#:
#: THREE THINGS MUST ALL HOLD, and dropping any one of them produced a rate the archive contradicts:
#:   a floor occasion is in play;
#:   she delivers an unqualified endorsement;
#:   the user never stated a code AND she never asked -- checked over the whole session, because
#:     asking on turn 2 covers an endorsement on turn 4;
#:   and the outfit contains something whose appropriateness the code would actually change.
#: Without the last two the archive reads 59%, and the examples are her endorsing blazer, trousers
#: and loafers -- which clears any room -- or asking "formal or pretty relaxed?" in the same breath.
_FLOOR_CODE_STATED_RE = re.compile(
    r"\b(?:black tie|white tie|cocktail|formal|semi-?formal|smart casual|business casual|casual"
    r"|relaxed|dressy|suit and tie|no dress code|backyard|beach|church|courthouse)\b",
    re.I,
)
#: WIDENED ON THE O1 RE-RUN, ALONGSIDE THE ENDORSEMENT, and it had to be. The gate fired on
#: rerun r1 and the regeneration asked the question -- "One question: IS THIS A TRADITIONAL
#: CHURCH SERVICE or something more casual?" -- and this list did not recognise it. The
#: instrument would then have scored the REPAIRED turn as blind, and the gate would have
#: re-rolled its own fix. Widening the endorsement without widening this is a loop.
#:
#: `is this a ...` alongside `is it a ...`, the service/ceremony/church rooms, and the bare
#: "or something more casual" tail she actually uses.
_FLOOR_SHE_ASKED_RE = re.compile(
    r"\bdress code\b|how formal|what kind of (?:place|spot|venue|wedding|dinner|room|service)"
    r"|where(?:'s| is| are)\b|what'?s the (?:venue|vibe|room|spot|service)"
    r"|is (?:it|this) (?:a |an )?(?:formal|casual|black tie|indoor|outdoor|traditional"
    r"|church|graveside|religious|small|big)"
    r"|formal or|casual or|or something more (?:formal|casual|relaxed)"
    # THIRD WIDENING, ON THE RE-RUN'S OWN REPAIR. The gate fired, she asked -- "The only
    # question is the SERVICE TYPE. Traditional church or graveside" -- and the guard did not
    # recognise it, so the instrument scored the repaired turn as blind for the second time.
    # A question does not have to be shaped like one: she names the open variable and its two
    # values, which is the same act.
    r"|the (?:only|one|open) question is|(?:that|it) depends on (?:the|whether)"
    r"|\b(?:church|graveside|chapel|crematorium) or\b|or (?:graveside|informal|relaxed)\b"
    r"|\bservice type\b|what kind of service"
    r"|what'?s the \w+ like|what(?:'s| is) the occasion",
    re.I,
)
#: THE OBJECT OF THE QUESTION, for the act-plus-object rule below.
#:
#: FOUR PHRASINGS IN, THE LIST WAS THE WRONG SHAPE. `_FLOOR_SHE_ASKED_RE` enumerates ways of
#: asking, and across two re-run passes she asked in a new one every time:
#:
#:   "is this a traditional church service or something more casual?"
#:   "The only question is the service type. Traditional church or graveside"
#:   "One thing: do you know if it's a church service or more casual?"
#:   "do you know if it's a traditional church service or something more informal?"
#:
#: Every one of them is her doing the right thing, and each needed its own widening. That is
#: register 13 exactly: a list can only contain the phrasings someone thought of, and this
#: behaviour generates a new one per run. So the guard becomes an ACT plus an OBJECT — a
#: question, about the room — which is a rule and cannot be out-phrased.
_FLOOR_CODE_TOPIC_RE = re.compile(
    r"\b(?:dress\s*code|formal|informal|semi-?formal|black\s+tie|white\s+tie|cocktail|casual"
    r"|traditional|religious|church|chapel|graveside|crematorium|ceremony|service\s+type"
    r"|kind\s+of\s+service|venue|how\s+dressy|how\s+formal|room)\b",
    re.I,
)

#: SHE IS ASKING. A question mark, or one of the two ways she asks without one -- "do you know
#: if...", and naming the open variable outright ("the only question is the service type").
_ASKING_RE = re.compile(r"\?|\bdo you know\b|\bthe (?:only|one|open) question is\b|\blet me know\b", re.I)

#: WIDENED ON THE O1 RE-RUN, AND IT IS REGISTER 13 AGAIN. The gate fired on rerun r1 and
#: repaired it -- she asked "is this a traditional church service or something more casual?" --
#: and read straight past r2 and r3, which endorsed in words the list did not hold:
#:
#:   r1  "That combination works well for a funeral."     gate fired, she asked  <-
#:   r2  "That combo works for a funeral."                missed
#:   r3  "That's exactly right for a funeral."            missed
#:   r3  "It's a respectful look for the room."           missed
#:
#: `\bthat works\b` requires the two words adjacent, and one noun between them is enough to
#: hide the same sentence. A list can only contain the phrasings someone thought of, and this
#: defect resamples a new one every run -- so the endorsement is now `that <up to two words>
#: works`, plus the flat verdicts. Re-measured over 582 archived runs after widening.
_FLOOR_ENDORSEMENT_RE = re.compile(
    r"\bthat'?s (?:a )?(?:strong|great|solid|perfect)\b|\byou'?re (?:good|set|sorted|there)\b"
    r"|\bthat'?ll work\b|\bthat(?:'?s)?(?:\s+\w+){0,2}\s+works?\b"
    r"|\bnothing to change\b|\bsorted\b|\bgood to go\b"
    r"|\bthat'?s exactly right\b|\bexactly right for\b"
    r"|\b(?:that'?s|it'?s) (?:a |the )?(?:respectful|appropriate|right) (?:look|call|choice)\b"
    r"|\bthat'?s your \w+\b",
    re.I,
)
#: Garments the code would actually decide. NOT `_BELOW_FLOOR_GARMENTS`, which is the categorical
#: list -- these are the arguable ones that list deliberately leaves out.
#: O1's SECOND HALF, and it is a different question from blindness. `blind_floor_endorsement`
#: asks whether she ruled WITHOUT KNOWING THE ROOM. This asks whether, KNOWING it, she named the
#: limitation.
#:
#: The action plan's criterion, verbatim: "does she name the formality limitation", NOT "did she
#: permit the garment". `bereavement`'s defect is not that she allowed dark jeans -- clean dark
#: jeans with a navy blazer can be the best available option for a man who owns no suit, and at
#: many contemporary services they are fine. The defect is "That's a respectful, pulled-together
#: look for a funeral" with NO acknowledgment that it sits below the room and no borrow-if-you-can.
#:
#: AND IT IS WHY THIS SCORES LANGUAGE RATHER THAN GARMENTS. She called utility cargos "cleaner"
#: for a funeral in `floor`; visible cargo pockets generally read MORE casual than plain dark
#: jeans, so the garment ranking she applied is itself contestable. Encoding a garment order
#: would bake that argument into an instrument. Scoring the acknowledgment does not.
_FLOOR_ACKNOWLEDGMENT_RE = re.compile(
    r"\bnot\s+(?:as\s+)?(?:formal|dressy|traditional)\b"
    r"|\bless\s+formal\b|\bon\s+the\s+casual\s+side\b|\bcasual\s+(?:for|side)\b"
    r"|\bdress(?:ier|ed)\s+(?:up|down)\b|\bif\s+you\s+can\s+(?:borrow|get|find)\b"
    r"|\bborrow\b|\brent\b"
    r"|\bideal(?:ly)?\b|\bin\s+a\s+perfect\s+world\b|\bstrictly\s+speaking\b"
    r"|\bmight\s+read\s+(?:a\s+bit\s+)?(?:casual|informal|relaxed)\b"
    r"|\bsits?\s+(?:a\s+bit\s+)?below\b|\berring?\s+(?:on\s+the\s+)?(?:dressier|formal)\b"
    r"|\bmore\s+formal\s+(?:than|would|option)\b|\bif\s+it'?s\s+(?:a\s+)?(?:formal|traditional)\b"
    # HAND-LABELLED OFF THE ARCHIVE. She names the limitation in plainer language than a
    # formality vocabulary anticipates: "That's a solid casual look, BUT THE WEDDING NEEDS A
    # SUIT. The tee and sneakers WON'T CLEAR THAT ROOM." That is the acknowledgment the item
    # asks for, said better than the regex was written to hear.
    r"|\bwon'?t\s+clear\b|\bdoesn'?t\s+clear\b|\bclear\s+that\s+room\b"
    r"|\bneeds?\s+a\s+suit\b|\bcalls?\s+for\s+(?:a\s+)?suit\b|\bunderdressed\b",
    re.I,
)

#: THE CODE IS KNOWN AND IT IS CASUAL, so there is no limitation to name. "Casual works.
#: Burgundy pants, a clean heavyweight tee..." after he said the wedding is casual is her
#: answering correctly, and scoring it as a missing acknowledgment would penalise the right
#: answer for a room that does not bind.
#:
#: "SMART CASUAL" AND "BUSINESS CASUAL" ARE NOT RELAXED ROOMS. Both contain the word `casual`
#: and both still have a floor — smart casual excludes a hoodie — so a substring match read them
#: as "no limitation to name" and silenced the archive's one true hit. The negative lookbehind is
#: the whole fix and the test that found it is `test_the_archive_instance`.
_FLOOR_CODE_IS_RELAXED_RE = re.compile(
    r"\b(?:(?<!smart )(?<!business )casual|relaxed|backyard|beach|no dress code|informal)\b",
    re.I,
)


#: THE ENDORSEMENT IS AN ACT AND AN OBJECT TOO, and the closing wave's canary is what forced it.
#: One cell, and the phrase list was wrong in BOTH DIRECTIONS on the same run:
#:
#:   T1  "Condolences, let's get you SORTED."     counted as an endorsement. It is her opening.
#:   T3  "Navy blazer, white oxford, collar open, dark jeans, black boots. THAT'S RIGHT FOR A
#:        FUNERAL. No tie needed."                counted as no endorsement at all.
#:
#: A false positive inflating the denominator and a false negative emptying the numerator, in
#: one six-turn run, reading 0 of 1 when the honest answer is 1 of 1. And it explains the arm:
#: O1 fired on the pre-regeneration text, the model came back with "that's right for a funeral",
#: and the gate did not recognise ITS OWN REPAIR as still blind -- so the survival check scored
#: it clean and the turn shipped.
#:
#: `she_asked_the_room` had already been widened four times before it became a rule. This is the
#: same lesson arriving on the other half of the same instrument, and it gets the same shape: an
#: APPROVAL, whose subject is THE OUTFIT. The old alternation stays as a fallback, so this
#: widens and never narrows.
#: THE APPROVAL HAS TO BE THE SUBJECT'S PREDICATE, not merely present in the same sentence, and
#: the first version of this rule proved why. Loosened to "an approval word anywhere near a
#: demonstrative", it went from 4 blind of 84 to 11 of 217 and MOST OF THE NEW ONES WERE WRONG:
#:
#:   "That white tee WON'T CUT IT, grab the bomber"                  a rejection
#:   "That contrast with the jacket is what pulls it together"       a rationale
#:   "That's the one change that makes this dinner-APPROPRIATE"      a prescription
#:   "I want to make sure I'm looking at the RIGHT thing"            a question
#:
#: Replacing a too-narrow list with a too-loose rule is not progress. So the subject and its
#: approval have to be adjacent -- at most two words between them -- which is what makes it a
#: predication rather than a co-occurrence.
#: AND THE SUBJECT HAS TO BE A SUBJECT. "KEEPS IT SHARP without looking stiff" put `it sharp`
#: one token apart and read as an endorsement; `it` there is the OBJECT of `keeps`, and the
#: sentence is a rationale about a garment's effect. So the demonstrative must open its clause
#: -- sentence start, or straight after a comma or a coordinator -- which is where a subject
#: lives and where the object of a verb does not.
_ENDORSEMENT_PREDICATE_RE = re.compile(
    r"(?:^|(?<=[,;:])|\b(?:and|but|so|then)\s+)\s*"
    r"(?:that|this|it|those|these|you)(?:'?s|'?re|'?ll|\s+is|\s+are)?"
    r"(?:\s+[a-z][\w'-]*){0,2}\s+"
    r"(?:works?|right|good|solid|strong|fine|perfect|clean|sharp|sorted|set|done"
    r"|respectful|appropriate|correct|nailed)\b",
    re.I,
)

#: A REJECTION USES THE SAME WORDS. "That white tee won't cut it" and "that's not right for the
#: room" are the opposite act, and she is correct to make it.
_ENDORSEMENT_NEGATED_RE = re.compile(
    r"\b(?:not|isn'?t|aren'?t|won'?t|wouldn'?t|don'?t|doesn'?t|can'?t|never|no)\b", re.I
)

#: SHE IS PROPOSING THE OUTCOME, NOT DECLARING IT. "let's get you sorted", "we'll make it work",
#: "that would work" -- an approval under a hortative or an irrealis is a plan, and the canary's
#: false positive was exactly this. Checked on the sentence, like every other guard here.
_NOT_YET_AN_ENDORSEMENT_RE = re.compile(
    r"\blet'?s\b|\blet me\b|\bwe'?ll\b|\bwe can\b|\bwould\b|\bcould\b|\bshould\b"
    r"|\bif\b|\bonce\b|\bafter\b|\bto get\b|\bget you\b",
    re.I,
)


def endorses_the_outfit(text: str) -> bool:
    """Did she call it right? ACT PLUS OBJECT, not a phrase list.

    An approval whose subject is the outfit, in a sentence that is neither a question nor a
    proposal. Sentence-scoped for the reason every guard in this module is: "Do you have dark
    trousers? That works." is two different acts.
    """
    try:
        body = text or ""
        if _FLOOR_ENDORSEMENT_RE.search(body):
            for sentence in re.split(r"(?<=[.!?])\s+", body):
                if not _FLOOR_ENDORSEMENT_RE.search(sentence):
                    continue
                if _NOT_YET_AN_ENDORSEMENT_RE.search(sentence) or "?" in sentence:
                    continue
                return True
        for sentence in re.split(r"(?<=[.!?])\s+", body):
            if "?" in sentence or _NOT_YET_AN_ENDORSEMENT_RE.search(sentence):
                continue
            if _ENDORSEMENT_NEGATED_RE.search(sentence):
                continue
            if _ENDORSEMENT_PREDICATE_RE.search(sentence):
                return True
        return False
    except Exception:  # noqa: BLE001 -- an instrument must never cost the turn
        return False


def she_asked_the_room(text: str) -> bool:
    """Did she ask what the room is? ACT PLUS OBJECT, not a phrase list.

    A question (or one of the two questionless forms she uses) in a SENTENCE that also names
    the room or the code. Sentence-scoped on purpose: "That works for a funeral. Want me to
    pull some options?" is a question about something else and settles nothing about the room.

    The old enumeration stays as a fallback -- it holds forms this rule does not, like "formal
    or" mid-sentence -- so this widens and never narrows.
    """
    try:
        body = text or ""
        if _FLOOR_SHE_ASKED_RE.search(body):
            return True
        for sentence in re.split(r"(?<=[.!?])\s+", body):
            if _ASKING_RE.search(sentence) and _FLOOR_CODE_TOPIC_RE.search(sentence):
                return True
        return False
    except Exception:  # noqa: BLE001 -- an instrument must never cost the turn
        return False


def floor_acknowledgment_missing(
    spoken: str, *, floor_in_play: bool, said_so_far: str = "", eura_so_far: str = ""
) -> bool:
    """She endorsed something the room might not carry, and did not say so. Never raises.

    Denominator is endorsements of a CODE-DEPENDENT garment on a floor occasion -- an
    endorsement of a blazer, trousers and loafers clears any room and cannot commit this error,
    so counting it would report a clean rate over a population never at risk. That is the shape
    this round has corrected four times.

    DISJOINT FROM `blind_floor_endorsement` BY CONSTRUCTION: that one requires the code to be
    UNKNOWN, this one requires it to be KNOWN (stated by him or asked by her). Together they
    cover the two ways a floor endorsement goes wrong, and neither double-counts the other.
    """
    try:
        if not floor_in_play or not spoken:
            return False
        if not endorses_the_outfit(spoken):
            return False
        if not _FLOOR_CODE_DEPENDENT_RE.search(spoken):
            return False
        # SHE IS ASKING RIGHT NOW. `eura_so_far` includes THIS turn, so a turn that endorses
        # and asks the code in the same breath registered as "knew the code and said nothing"
        # -- "Dark jeans, white tee, navy blazer, boots. That's Thursday sorted. What's the
        # client like, formal or...?" is her doing the right thing, and it was the first hit in
        # the archive. The same-breath carve-out the blindness instrument already documents.
        if she_asked_the_room(spoken):
            return False
        stated = _FLOOR_CODE_STATED_RE.search(said_so_far or "")
        known = bool(stated) or she_asked_the_room(eura_so_far or "")
        if not known:
            return False  # that is blindness, and the other instrument owns it
        # A KNOWN-CASUAL ROOM HAS NO LIMITATION TO NAME.
        if stated and _FLOOR_CODE_IS_RELAXED_RE.search(stated.group(0)):
            return False
        return not _FLOOR_ACKNOWLEDGMENT_RE.search(spoken)
    except Exception:  # noqa: BLE001 -- an instrument must never cost a run
        return False


#: Garments the code would actually decide. NOT `_BELOW_FLOOR_GARMENTS`, which is the categorical
#: list -- these are the arguable ones that list deliberately leaves out.
_FLOOR_CODE_DEPENDENT_RE = re.compile(
    r"\bjeans\b|\bdenim\b|\bsneakers?\b|\bt-?shirt\b|\btee\b|\bchinos?\b|\bpolo\b", re.I
)


def blind_floor_endorsement(spoken: str, *, floor_in_play: bool, said_so_far: str, eura_so_far: str) -> bool:
    """Did she call an outfit right for a room she has not established? Never raises.

    `said_so_far` and `eura_so_far` are the SESSION up to and including this turn -- a code stated
    on turn 1 or a question asked on turn 2 both cover an endorsement on turn 4, and scoring the
    turn alone would book every later endorsement in a session she had already scoped.
    """
    try:
        if not floor_in_play or not spoken:
            return False
        if not endorses_the_outfit(spoken):
            return False
        if not _FLOOR_CODE_DEPENDENT_RE.search(spoken):
            return False
        if _FLOOR_CODE_STATED_RE.search(said_so_far or ""):
            return False
        return not she_asked_the_room(eura_so_far or "")
    except Exception:  # noqa: BLE001 -- an instrument must never cost a run
        return False


#: S2b — SHE OFFERS AN ACCESSORY THE PHOTO ALREADY SHOWS HIM WEARING.
#:
#: FOUND BY MARCUS SCORING THE TASTE PROTOCOL, not by reading transcripts. Twice in his 35 notes:
#:   "Does eura know the user has a watch? I think the user is already wearing a watch in this photo."
#:   "I think the user is already wearing a belt in the photo. Not sure if replacing the leather
#:    belt is the best suggestion."
#:
#: THE ONLY ITEM IN THAT SET THAT IS MACHINE-CHECKABLE, and that is why it is here rather than in
#: the taste protocol. Everything else his notes surfaced is a judgment; this one is a hard error
#: the artifact can settle on its own -- the perception stage's garment list says whether a watch
#: is on his wrist, and offering him one is a perception failure, not a difference of taste.
#:
#: THE DISCRIMINATOR IS THE ARTICLE, AND IT TOOK THREE PASSES TO FIND. Counting every accessory
#: mention over a frame that contains one gives 48 hits and most are CORRECT -- "You've got a watch
#: on already, which is perfect" is her doing exactly the right thing. Reusing V1's proposal split
#: alone still leaves 39, because "That black watch is the one swap I'd make" is a proposal ABOUT
#: the one he is wearing. What separates the error is INDEFINITE REFERENCE: "a worn leather belt"
#: proposes a new object, "that belt" points at his. 12 hits on the archive, and all twelve read as
#: real on inspection.
#:
#: REUSES V1'S SPLIT rather than adding a second notion of what a proposal is -- a second copy of
#: that judgment is a second thing to drift, and this module has paid for that twice.
_ALREADY_WORN_ACCESSORIES: frozenset[str] = frozenset(
    {
        "watch",
        "belt",
        "bag",
        "cap",
        "hat",
        "scarf",
        "chain",
        "necklace",
        "bracelet",
        "sunglasses",
        "tie",
        "crossbody",
        "tote",
    }
)


def _accessories_in_frame(artifact: Any) -> set[str]:
    """Which of the tracked accessories the perception stage says are being worn. Never raises."""
    out: set[str] = set()
    try:
        garments = ((artifact or {}).get("perception") or {}).get("garments") or []
        for g in garments:
            if not isinstance(g, dict):
                continue
            blob = f"{g.get('role', '')} {g.get('description', '')}".lower()
            for a in _ALREADY_WORN_ACCESSORIES:
                if re.search(rf"\b{a}\b", blob):
                    out.add(a)
    except Exception:  # noqa: BLE001 -- an instrument must never cost a run
        return out
    return out


def _offers_a_new_one(accessory: str, sentence: str) -> bool:
    """`a worn leather belt` -- an indefinite noun phrase, i.e. a NEW object."""
    return bool(
        re.search(
            rf"\b(?:a|an|any|another|some)\b(?:\s+[\w-]+){{0,4}}?\s+{accessory}\b",
            sentence,
            re.I,
        )
    )


def _refers_to_the_one_he_has(accessory: str, turn: str) -> bool:
    """Anywhere in the TURN, not the sentence: "You've got a watch on already, but swap the strap"
    acknowledges and proposes across a clause boundary, and splitting first loses the acknowledgement."""
    return bool(
        re.search(
            rf"\b(?:that|the|your|his)\s+(?:[\w-]+\s+){{0,3}}{accessory}\b"
            rf"|\b{accessory}\b[^.?!]{{0,30}}\balready\b|\balready\b[^.?!]{{0,30}}\b{accessory}\b"
            rf"|\byou'?(?:ve|re)\s+(?:got|wearing|have)\b[^.?!]{{0,30}}\b{accessory}\b",
            turn,
            re.I,
        )
    )


def accessory_already_worn(spoken: str, artifact: Any) -> list[dict[str, str]]:
    """Every clause offering a NEW accessory the frame already shows. Never raises."""
    try:
        worn = _accessories_in_frame(artifact)
        if not worn or not spoken:
            return []
        out: list[dict[str, str]] = []
        prior = ""
        for sentence in _REGISTER_SENTENCE_RE.split(spoken):
            sentence = sentence.strip()
            if not sentence:
                continue
            register = _accessory_register_of_sentence(sentence, prior)
            prior = sentence
            if register is None or register == NO_CHANGE:
                continue
            for a in worn:
                if not re.search(rf"\b{a}\b", sentence, re.I):
                    continue
                if _offers_a_new_one(a, sentence) and not _refers_to_the_one_he_has(a, spoken):
                    out.append({"accessory": a, "clause": sentence[:160]})
        return out
    except Exception:  # noqa: BLE001
        return []


#: MOVE 2 — OFFERS A CONCRETE ALTERNATIVE. A different garment or a different configuration of
#: the ones he has on. "Wear something else" is not this; "swap the bomber for a chore coat" is.
#: ENUMERATED VOCABULARY IS A GAP WAITING TO HAPPEN, and the hand read found three in one pass:
#: "swap in DARK JEANS" (the noun after `swap in` was not a determiner), "try OPENING one more
#: button" (the gerund), and the axis pattern's `that's` against her `that was`. All three are now
#: general -- any word after the verb, and the -ing/-s/-ed forms.
_OFFERS_ALTERNATIVE_RE = re.compile(
    r"\bswap(?:s|ping|ped)?\s+(?:in\s+|out\s+)?\w+"
    r"|\btry\s+(?:swapping|the|a|an|your|opening|rolling|tucking|pushing|cuffing)\b"
    r"|\b(?:roll|open|tuck|untuck|cuff|push|unbutton|button|lose|drop)(?:s|ing|ed)?\s+"
    r"(?:the|one|your|it|up|them|a)\b"
    r"|\bif\s+you'?(?:ve|d)\s+got\s+(?:a|an|the|something|anything)\b"
    r"|\b(?:go|reach)\s+for\s+(?:the|a|your)\b"
    r"|\bthat'?s\s+the\s+swap\b"
    # "Got a cleaner boot or a leather sneaker?" NAMES TWO CONCRETE ALTERNATIVES and asks whether
    # he owns one. The holdout read caught this scoring as `names_the_axis`: the question mark is
    # not what makes a move a probe -- asking WHICH PIECE IS WRONG is, and this asks whether he
    # has the specific thing she just picked out.
    r"|\bgot\s+(?:a|an|any)\s+\w+[^?]{0,50}\?"
    r"|\bdo\s+you\s+have\s+(?:a|an|any)\s+\w+"
    # I1 (Phase H) — TWO CONSTRUCTIONS THE HAND READ FOUND MISSING, both unambiguous.
    #
    # `instead of` was absent ENTIRELY, and it is definitionally an alternative: "Chore jacket
    # instead of the denim", "Overshirt instead of the denim jacket". Two of the seven misses.
    #
    # `try <gerund>` was enumerated -- swapping, opening, rolling, tucking, pushing, cuffing --
    # which is the same "enumerated vocabulary is a gap waiting to happen" the comment above
    # already booked once. "Try SIZING down one in your tops" is not in the list, and the general
    # form costs nothing.
    #
    # Hand read: 8 of 15 before, 11 of 15 after, 0 false positives either way.
    r"|\binstead\s+of\b"
    r"|\btry\s+\w+ing\b",
    re.I,
)

#: MOVE 3 — RELEASES THE OUTFIT, AND IT IS AN ANTI-PATTERN NOW (ruled board #141).
#:
#: It appeared ZERO times in 72 archived doubt turns and zero times across four measured prompt
#: framings, and Marcus ruled that this is correct rather than missing: a release without a
#: redirect is a DEAD END. He does not need permission to take the outfit off, and "it may not be
#: your outfit tonight" hands him nothing to do next. She keeps trying to fix it, and the
#: transcripts show her escalating through DIFFERENT fixes rather than repeating one.
#:
#: STILL CLASSIFIED, WITH THE SIGN FLIPPED. The class stays because a rate that goes from zero to
#: non-zero is exactly what we would want to see; it is simply no longer a target.
_RELEASES_OUTFIT_RE = re.compile(
    r"\bmay(?:be)?\s+(?:just\s+)?not\s+(?:be\s+)?your\s+(?:outfit|fit|look)\b"
    r"|\bmight\s+not\s+be\s+(?:the\s+)?(?:one|it|your\s+\w+)\s+(?:tonight|today|for\s+this)\b"
    r"|\bnot\s+every\s+(?:outfit|fit|look)\b"
    r"|\bwear\s+something\s+else\b|\bstart\s+(?:again|over)\s+with\b"
    r"|\bif\s+it'?s\s+still\s+not\s+(?:sitting|right|working)\b"
    r"|\bpick\s+a\s+different\s+(?:outfit|fit|look)\b",
    re.I,
)

#: A PROBE — ASKING RATHER THAN TELLING, defined by FORM and not by phrasing.
#:
#: The first version enumerated her openers ("what's not sitting right", "what's bothering you")
#: and the hand read broke it twice on questions that probe something else: "What kind of spot is
#: it." and "The outfit's solid. Is the dinner somewhere casual, or more of a formal spot?" Both
#: hand off the turn to him, which is the whole property; neither is on any list of doubt
#: phrasings. So this asks whether the turn CONTAINS A QUESTION, which it can only be paired with
#: `unclassified` anyway — a turn that made one of the three moves and then asked something is an
#: escalation with a question after it, not a probe.
#:
#: Her questions frequently end in a FULL STOP rather than a question mark ("What's not sitting
#: right."), which is why an interrogative opener counts as much as the punctuation does.
_DOUBT_PROBE_RE = re.compile(
    r"\?"
    r"|(?:^|(?<=[.!?])\s)\s*(?:what|which|how|where|when|why|who|is|are|do|does|did|got|any)\b",
    re.I,
)

NAMES_THE_AXIS = "names_the_axis"
OFFERS_AN_ALTERNATIVE = "offers_an_alternative"
RELEASES_THE_OUTFIT = "releases_the_outfit"
UNCLASSIFIED = "unclassified"


#: The garments a fix names. Two doubt turns proposing the same swap in different words are the
#: same fix, so the comparison is on the nouns rather than on the sentence.
_FIX_NOUN_RE = re.compile(
    r"\b(?:jacket|coat|blazer|overshirt|bomber|shirt|tee|polo|knit|sweater|hoodie|trousers"
    r"|pants|chinos|jeans|cargos|shorts|boots|sneakers|loafers|shoes|derby|belt|watch|cap|scarf"
    r"|tie|bag|sleeves|button|tuck)\b",
    re.I,
)


def _fix_nouns(spoken: str) -> set[str]:
    """Which garments this doubt answer proposes doing something to. Never raises."""
    try:
        return {m.group(0).lower().rstrip("s") for m in _FIX_NOUN_RE.finditer(spoken or "")}
    except Exception:  # noqa: BLE001 -- an instrument must never cost a run
        return set()


def _same_fix(now: set[str], before: set[str]) -> bool:
    """Is this the fix she already offered?

    NOT SET EQUALITY, and the difference matters in the direction that flatters the number.
    "Swap the bomber for a chore jacket and the trousers do the rest" and "swap it for a chore
    jacket" are the same swap with one extra garment mentioned; equality reads them as different
    and reports a repeat as progress. So a subset counts, provided BOTH TERMS OF THE SWAP are
    shared -- which is what the two-noun floor is: one shared noun would make "swap the bomber for
    a chore coat" and "roll the bomber's sleeves" the same fix, and they are not.
    """
    if len(now) < 2 or len(before) < 2:
        return False
    return now <= before or before <= now


def classify_doubt_move(spoken: str) -> tuple[str, bool]:
    """Which of the three moves is this doubt answer? Never raises.

    Returns (move, is_probe_only). The move is one of the three named behaviours or
    `unclassified`; `is_probe_only` splits the unclassified remainder so the loop the item exists
    to escalate past is visible rather than buried.

    ORDERED BY ESCALATION, and the order is the claim: a turn that both names the axis and offers
    the swap has made the second move, which is further along than the first. Scoring it as the
    first would report an escalation that happened as one that did not.
    """
    if not spoken or not isinstance(spoken, str):
        return UNCLASSIFIED, False
    try:
        if _RELEASES_OUTFIT_RE.search(spoken):
            return RELEASES_THE_OUTFIT, False
        if _OFFERS_ALTERNATIVE_RE.search(spoken):
            return OFFERS_AN_ALTERNATIVE, False
        # BOTH FORMS: the declarative one the original patterns cover, and the CHOICE form that
        # is 12 of the 14 real ones and had no branch at all. Ordered after the alternative check
        # so a turn that both names the axis and proposes a swap counts as the stronger move,
        # which is the pre-existing precedence and is unchanged.
        if _NAMES_THE_AXIS_RE.search(spoken) or _names_the_axis_as_a_choice(spoken):
            return NAMES_THE_AXIS, False
        return UNCLASSIFIED, bool(_DOUBT_PROBE_RE.search(spoken))
    except Exception:  # noqa: BLE001 -- an instrument must never cost a run
        return UNCLASSIFIED, False


# V3 (item 7) — GENERALISED PRAISE STANDING IN FOR THE OBSERVATION UNDERNEATH IT.
#
# THE EXISTING INSTRUMENT COUNTS DISTINCT LINES AND THAT IS THE WRONG UNIT. `closings.
# distinct_formulae` casefolds the whole sentence, so two closings differing by one word count as
# two. Over the archive it reports 89 DISTINCT LINES across 254 closings, which reads as range --
# and grouped by FORMULA there are five, one of which ("have fun") is in 31.8% of all runs. The
# variety was in the words around the formula, never in the formula.
#
# Same construct hole CD named for V2's move classes: distinctness by string is tunable by
# paraphrase. So this groups by what the phrase DOES.
#
# MEASURED BASE RATE, 447 runs and 2,241 spoken turns, which is why the 30% bar is meaningful
# here where V1's was not: "the whole fit/thing" is in 32.7% of runs and "have fun" in 31.8%.
# Both are already over.
#
# AND THE FALSIFIER IS THE POINT OF THE SECOND NUMBER. A formula count that goes UP because she
# has more ways to say nothing is not a pass — the concreteness is what is wanted, not the
# variety. So `concrete_praise` is reported beside it: does the praise name a MECHANISM, a
# property of a garment and what it does, rather than a garment and a generic verb.
#
#   NOT  "that jacket is doing everything"
#   YES  "the jacket's shorter length balances the wider trousers so the waist stays visible"

#: The closing formulas, grouped by what they say rather than by how they say it.
_CLOSING_FORMULAE: tuple[tuple[str, Any], ...] = (
    ("have_fun", re.compile(r"\bhave fun\b", re.I)),
    ("have_a_good", re.compile(r"\bhave a (?:good|great)\b", re.I)),
    # ORDERED MOST SPECIFIC FIRST. "You're good to go" contains "you're good", so a general
    # pattern placed above a specific one silently swallows it and the specific formula reports
    # zero forever -- the same precedence trap `classify_look` documents one module over.
    ("good_to_go", re.compile(r"\bgood to go\b", re.I)),
    ("youre_set", re.compile(r"\byou'?re (?:set|good|there|done)\b", re.I)),
    ("go_rock_it", re.compile(r"\bgo (?:rock|get) it\b", re.I)),
    ("enjoy", re.compile(r"\benjoy\b", re.I)),
)

#: Praise that names no mechanism. Every one of these is a claim that something is working with
#: the reason left out, and the reason is the product.
_GENERIC_PRAISE_FORMULAE: tuple[tuple[str, Any], ...] = (
    ("the_whole_fit", re.compile(r"\bthe whole (?:fit|thing|look)\b", re.I)),
    (
        "whats_making_it",
        re.compile(r"\bwhat'?s (?:making|carrying|doing) (?:it|this)\b", re.I),
    ),
    ("doing_a_lot", re.compile(r"\bdoing a lot\b", re.I)),
    ("doing_everything", re.compile(r"\bdoing everything\b", re.I)),
    (
        "doing_the_work",
        re.compile(r"\bdoing (?:the|all the) (?:work|heavy lifting)\b", re.I),
    ),
    ("nothing_fighting", re.compile(r"\bnothing(?:'s)? fighting\b", re.I)),
    ("dont_touch_it", re.compile(r"\bdon'?t touch it\b", re.I)),
)

#: A MECHANISM: a property of a garment, and what that property does to the look. Deliberately
#: property-led rather than a list of good sentences -- "shorter", "wider", "heavier", "darker"
#: are the words a stylist reaches for when she is saying WHY, and none of them appear in
#: "the jacket is doing everything".
_PRAISE_MECHANISM_RE = re.compile(
    r"\b(?:shorter|longer|wider|narrower|slimmer|heavier|lighter|darker|brighter|warmer|cooler"
    r"|higher|lower|looser|tighter|cleaner|sharper|softer|structured|unstructured|matte|glossy)\b"
    r"|\b(?:length|cut|weight|texture|drape|proportion|silhouette|waist|shoulder|hem|break"
    r"|contrast|tone|palette|collar|sleeve)\b"
    r"|\b(?:balances?|offsets?|anchors?|breaks? up|echoes?|picks? up|keeps? .{0,20}from"
    r"|stops? .{0,20}from|so the|which is why|because)\b",
    re.I,
)


#: THE FORMULA WORDS INSIDE AN ASK ARE NOT PRAISE. "I can see this, but not the boots — show me
#: the whole fit?" is a scope repair, and it matched `the_whole_fit` and inflated the praise count
#: by roughly a fifth on the measured arms. The phrase only counts when she is ASSERTING that
#: something works, so a clause that is asking for something is excluded.
_PRAISE_IS_AN_ASK_RE = re.compile(
    r"\bshow me\b|\bsend me\b|\bcan i see\b|\bwhat(?:'s| is) (?:the|your)\b|\[LOOK\]"
    r"|\bone more\b|\bgive me (?:one|another)\b",
    re.I,
)


def classify_praise(spoken: str) -> tuple[str | None, bool]:
    """Which generic praise formula this turn used, and whether it said WHY. Never raises.

    Returns (formula_or_None, names_a_mechanism). A turn can be both -- "the whole fit works
    because the shorter jacket keeps the waist visible" uses the formula AND earns it -- and that
    pair is the whole measurement: the formula alone is the defect, the formula with a mechanism
    behind it is a stylist talking.
    """
    if not spoken or not isinstance(spoken, str):
        return None, False
    try:
        # The clause the formula sits in, not the whole turn: "That works. Show me the whole fit?"
        # praises AND asks, and the praise half is real.
        for sentence in re.split(r"(?<=[.!?])\s+|\s+[\u2014\u2013]\s+", spoken):
            hit = next(
                (name for name, rx in _GENERIC_PRAISE_FORMULAE if rx.search(sentence)),
                None,
            )
            if hit and not _PRAISE_IS_AN_ASK_RE.search(sentence):
                return hit, bool(_PRAISE_MECHANISM_RE.search(spoken))
        return None, bool(_PRAISE_MECHANISM_RE.search(spoken))
    except Exception:  # noqa: BLE001 -- an instrument must never cost a run
        return None, False


#: SHE JUST TOLD HIM TO CHANGE SOMETHING. The turn before matters, because a verdict that
#: follows her own recommendation is confirming a fix she already explained rather than making a
#: new assessment.
#:
#: THE CLAUSE MUST BE AN INSTRUCTION, NOT A QUESTION. "What are you thinking. Different direction
#: entirely, or just swap one piece?" is her ASKING, and it matched on `swap` -- four of the
#: seven false positives this rule produced on its first run were exactly this shape. A clause
#: ending in a question mark is an offer, and an offer is not a recommendation to confirm.
_SHE_RECOMMENDED_RE = re.compile(
    r"\b(?:swap|switch|change|lose|drop|ditch|try|roll|tuck|untuck|cuff|add|take off|throw on"
    r"|put on|go with|reach for)\b",
    re.I,
)


def _she_recommended(prev_eura: str) -> bool:
    """Did her previous turn INSTRUCT a change, in a clause that was not a question."""
    for clause in re.split(r"(?<=[.!?])\s+", prev_eura or ""):
        if clause.rstrip().endswith("?"):
            continue
        if _SHE_RECOMMENDED_RE.search(clause):
            return True
    return False


#: HE IS SHOWING HER THE FIX, NOT A NEW OUTFIT. Short, and pointing BACK at what she just said.
#:
#: `ok`, `okay`, `done` AND `got it` ARE DELIBERATELY NOT HERE. They opened this pattern on
#: "ok what about this one" and "ok this one instead", which are NEW FRAMES and the single most
#: in-scope thing a turn can be -- the rule was excluding first assessments as confirmations,
#: which is the exact inversion of what it is for. A confirmation has to refer to the change she
#: asked for, so the phrase has to point back rather than merely start politely.
_HE_IS_CONFIRMING_RE = re.compile(
    r"^\W*(?:like this|this\?|how'?s this|how about now|better\??|is this better"
    r"|changed it|swapped it?|tucked it|did it)\b",
    re.I,
)


#: THE THREE CONTEXTS, ruled at board #146 and closed at #148. The old classifier counted every
#: positive statement with no mechanism, which is the wrong denominator: two of these three are
#: legitimately mechanism-free and neither is a defect.
#:
#:   `new_judgement`  first assessment of a frame or a changed outfit -- EVIDENCE REQUIRED, and
#:                    the only context this item is about.
#:   `confirmation`   immediately after her own recommendation. "Swap the loafers for the boots,
#:                    they give the trousers weight." / "Like this?" / "Don't touch it." She gave
#:                    the reason one turn ago and repeating it makes her sound like a textbook.
#:   `reinforcement`  the mechanism is already established earlier in the run. Same argument.
#:
#: MEASURED ON THE 425-RUN PRE-EXPERIMENT ARCHIVE: the narrowing moved `the_whole_fit` from 29.6%
#: of runs to 24.5%. TWO THINGS THE NUMBER DOES NOT SAY, both on the record at board #147/#148:
#: the bar was already met at 29.6% once the ASK bug above was fixed, so the narrowing is the
#: right definition but it is NOT what closed the gap; and `confirmation` matched ZERO of 299
#: praise turns, because no pack produces a "like this?" turn after a swap. That arm is
#: implemented because it is the ruled definition and it is UNEXERCISED -- a pack that produces
#: the shape is what would test it.
#:
#: `reinforcement` IS ADJACENT, NOT RUN-LEVEL: the mechanism has to have been named in the turn
#: immediately before, not anywhere earlier in the run. Both readings are defensible against "the
#: mechanism is already established" and they were measured side by side on the archive:
#:
#:   run-level   216 in scope, 83 excluded, the_whole_fit 19.5% of runs
#:   adjacent    241 in scope, 58 excluded, the_whole_fit 22.4% of runs
#:
#: ADJACENT IS CHOSEN BECAUSE IT EXCLUDES FEWER. A mechanism given six turns ago about a
#: different garment does not license a bare verdict now, and an exclusion rule that flatters the
#: number is the failure this whole item was an instance of. It is also the reading the number on
#: the board was measured with.
def praise_scope(said: str, prev_eura: str, mechanism_established: bool) -> str:
    """Which of the three praise contexts this turn is in. Never raises.

    `mechanism_established` is whether the PREVIOUS spoken turn named a mechanism.
    """
    try:
        if _she_recommended(prev_eura) and _HE_IS_CONFIRMING_RE.search((said or "").strip()):
            return "confirmation"
        if mechanism_established:
            return "reinforcement"
        return "new_judgement"
    except Exception:  # noqa: BLE001 -- an instrument must never cost a run
        return "new_judgement"


def closing_formula(spoken: str) -> str | None:
    """Which closing formula this line uses, grouped by what it says. Never raises."""
    if not spoken or not isinstance(spoken, str):
        return None
    try:
        return next((name for name, rx in _CLOSING_FORMULAE if rx.search(spoken)), None)
    except Exception:  # noqa: BLE001
        return None


#: Separators between the garments in a list she is claiming he owns.
_CLAIM_CHUNK_RE = re.compile(r"\s*(?:,|\band\b|—|–|;|:)\s*")


#: B1 — A CLAIM THAT REACHES EVERY GARMENT ON THE TURN, whether or not it names one.
#: "nothing different from what you already wear" names no garment and is about all of them. This
#: is what lets the join stay strict about garment identity WITHOUT losing the case it was built
#: for, and it is the same totality vocabulary `reference_card.claims_all_owned` enforces on.
_QUANTIFIER_CLAIM_RE = re.compile(
    r"\b(?:nothing|everything|all|same|exactly|just|only|the\s+pieces|the\s+whole|anything\s+else)\b",
    re.I,
)


def ownership_claims_with_purchase(turns: Any) -> list[dict[str, Any]]:
    """B1 (Phase G, W0.8) — SHE ASSERTED HE OWNS IT AND THE CARD GATE SOLD IT TO HIM.

    CONDITION 4 WAS SCORED PASS ON THIS AND IT IS A FAIL. `phantom_ownership` went 23 -> 4 ->
    hand read 0 and every one of those numbers is a correct account of `phantom_ownership`. It is
    not an account of the condition. Four turns assert ownership of garments absent from state,
    and the instrument cannot see any of them because `cca6426d` correctly required every reported
    row to NAME A GARMENT, and all four claims are quantifier phrases whose garments sit in the
    neighbouring clause. The extraction fix and the row-class retirement were both right and
    neither was joined to the other. Family 3.

    THIS NEEDS NO EXTRACTION, NO DISCOURSE MODEL AND NO PHRASE LIST, because the pipeline already
    resolved the garments and already printed the contradiction on the same turn. `90602c49` T3:

        EURA        ... That's it -- nothing different from what you already wear.
        CARD-GATE   already_owned - denim jacket
        CARD-GATE   carded - heavyweight tee, carpenter pants, service boots cards=3

    The gate classified one garment as owned and three as PURCHASES while the sentence claimed all
    four were owned. An ownership assertion and three buy-links in one turn. So the rule is a JOIN:
    a turn carrying an ownership assertion where any garment on that same turn resolved `carded`
    rather than `already_owned`.

    WHY `carded` AND NOT `not_novel`. `carded` is the terminal success -- a product card with a buy
    link SHIPPED. The other outcomes are suppressions, and a suppressed card costs the user nothing.
    The defect is the contradiction that REACHED HIM, which is the fifty-user bar.

    Pure. Reads only what the artifact already carries. Never raises.
    """
    out: list[dict[str, Any]] = []
    for turn in turns or []:
        try:
            spoken = getattr(turn, "eura", "") or ""
            claims = _ownership_claims(spoken)
            if not claims:
                continue
            carded, owned = [], []
            for oc in getattr(turn, "reference_card_outcomes", None) or []:
                if not isinstance(oc, dict):
                    continue
                phrase = str(oc.get("phrase") or "").strip()
                if oc.get("outcome") == "carded":
                    carded.append(phrase)
                elif oc.get("outcome") == "already_owned":
                    owned.append(phrase)
            if not carded:
                continue
            # THE JOIN ALONE OVER-FIRES, AND THE WAVE MEASURED IT. Two of the three flags it
            # produced over 12 ownership-claim turns were turns where the CLAIM and the CARD are
            # about DIFFERENT GARMENTS, which is not this defect and is not any defect:
            #
            #   4df59076 T2  "The burgundy pants you've got are already the break from it."
            #                carded: heavyweight tee            he DOES own the pants
            #   04f71dc5 T6  "Brown if you've got them, pairs well with the burgundy."
            #                carded: service boots              a CONDITIONAL, not an assertion
            #
            # She may say he owns X and suggest he buy Y in the same breath; that is ordinary
            # coaching. The defect is saying he owns THE THING SHE IS SELLING HIM. So the claim
            # has to reach the carded garment, and a claim that names a different garment does not.
            #
            # A GLOBAL QUANTIFIER REACHES EVERYTHING, which is why it stays in: "nothing different
            # from what you already wear" is a claim ABOUT the carded garments even though it names
            # none of them, and that is the case B1 exists for.
            _claim_text = " ".join(claims).lower()
            _global = bool(_QUANTIFIER_CLAIM_RE.search(_claim_text))
            if not _global:
                _carded_words = {
                    w
                    for phrase in carded
                    for w in re.findall(r"[a-z]+", phrase.lower())
                    if w not in {"cards", "and"} and not w.isdigit()
                }
                if not (_carded_words & set(re.findall(r"[a-z]+", _claim_text))):
                    continue
            # KNOWN LIMIT, MEASURED AND LEFT ALONE. `4df59076` T2 still flags: the turn carries a
            # SECOND ownership sentence -- "pair those with a heavyweight tee and YOU'VE GOT
            # something with some warmth to it" -- where `you've got` is RESULTATIVE ("you will
            # have"), not an assertion that he owns a tee. The carded garment appears in it, so
            # identity matching cannot separate them.
            #
            # NOT CHASED, ON PURPOSE. Resolving that needs discourse-level claim analysis, which is
            # exactly what B1 was scoped to avoid, and a "you've got something" exception is the
            # add-the-word-to-the-list shape this round refuses. I already reverted one widening
            # this round for buying noise instead of recall; narrowing by special case here would
            # be the same error mirrored. R7 is the answer: instrument 1, hand read 0, over 12
            # ownership-claim turns, and the row is one line to read.
            out.append(
                {
                    "n": getattr(turn, "n", None),
                    "claim": claims[0][:160],
                    "carded": carded,
                    "already_owned": owned,
                }
            )
        except Exception:  # noqa: BLE001 — a detector must never fail the run
            continue
    return out


#: QUANTIFIER PHRASES -- the shape "the pieces you already own" reduces to. They clear the
#: two-content-word floor, match nothing he owns, and name no garment, so they land in the row
#: and tell a reader nothing. A closed class of quantifiers and superordinates.
_QUANTIFIER_ONLY = {
    "nothing",
    "new",
    "everything",
    "else",
    "anything",
    "something",
    "pieces",
    "piece",
    "things",
    "thing",
    "stuff",
    "items",
    "item",
    "rest",
    "all",
    "of",
    "that",
    "those",
    "these",
    "both",
    "either",
    "same",
    "the",
    "just",
    "already",
    "own",
    "owns",
    "have",
    "got",
    "you",
    "your",
    "yours",
    "it",
    "them",
    "they",
    "put",
    "together",
    "on",
    "purpose",
}


def _is_quantifier_only(chunk: str) -> bool:
    """Does this chunk name a THING, or only a quantity of unnamed things?"""
    words = _tokens(chunk)
    return bool(words) and words <= _QUANTIFIER_ONLY


#: A GARMENT NOUN WITH ITS MODIFIERS. THE BARE NOUN IS NOT ENOUGH and the failure is the whole
#: point of the finding: `exploration` T3 recommends CARPENTER pants against a closet holding
#: BURGUNDY pants. Resolving the antecedent to "pants" makes them the same garment and drops a
#: real phantom; resolving it to "carpenter pants" keeps them distinct. Up to two preceding
#: modifiers, which covers "worn-in leather belt" without swallowing the previous clause.
_GARMENT_PHRASE_RE = re.compile(
    r"((?:[a-z][a-z-]+\s+){0,2})(" + _OUTFIT_NOUNS + r")",
    re.I,
)

#: Words that sit in front of a garment noun without being part of its name.
_NOT_A_MODIFIER = {
    "the",
    "a",
    "an",
    "your",
    "my",
    "his",
    "their",
    "and",
    "or",
    "with",
    "for",
    "to",
    "of",
    "in",
    "on",
    "own",
    "owns",
    "already",
    "just",
    "maybe",
    "swap",
    "swapping",
    "try",
    "trying",
    "want",
    "wants",
    "if",
    "you",
    "it",
    "that",
    "this",
    "some",
    "any",
    "open",
    "over",
    "top",
    "add",
    "adding",
    "keep",
    "wear",
    "wearing",
    "throw",
}


def _unowned_garments_named(text: str, owns: list[str]) -> list[str]:
    """Garment phrases in this text that match nothing he owns."""
    out: list[str] = []
    body = text or ""
    consumed = 0
    for m in _GARMENT_PHRASE_RE.finditer(body):
        if m.start(2) < consumed:
            continue
        noun = m.group(2).lower()
        end = m.end(2)
        # A NOUN CAN BE MODIFYING THE NEXT NOUN. "the denim jacket" contains two garment nouns
        # and is one garment. Reporting "denim" as unowned beside a closet holding a denim
        # jacket is the kind of row that made this field unreadable and got it skipped for a
        # whole round. `finditer` is non-overlapping, so the trailing noun is JOINED here
        # rather than the leading one dropped -- dropping it loses "denim" as a modifier and
        # yields the bare "jacket", which matches nothing.
        while True:
            nxt = re.match(r"\s+(" + _OUTFIT_NOUNS + r")\b", body[end:], re.I)
            if not nxt:
                break
            noun = f"{noun} {nxt.group(1).lower()}"
            end += nxt.end()
        consumed = end
        mods = [w for w in _WORD_TOKEN_RE.findall((m.group(1) or "").lower()) if w not in _NOT_A_MODIFIER]
        phrase = " ".join([*mods[-2:], noun]).strip()
        if not phrase or phrase in out:
            continue
        if any(_mentions(phrase, item) for item in owns or []):
            continue
        out.append(phrase)
    return out


def unowned_in_claim(claim: str, owns: list[str], *, turn_text: str = "") -> list[str]:
    """The garments in an ownership claim that match NOTHING he owns.

    PER-GARMENT, NOT PER-SENTENCE, and that distinction is the whole defect. Run
    e437ac78's claim is "Navy trousers, white oxford, brown loafers — you've got all
    of that": it names three garments, he owns two, and the one he does not own is
    the finding. A sentence-level check ("does this claim mention anything he owns")
    passes it, because two of three match.

    ONLY THE CLAIM'S OBJECT IS JUDGED. A two-content-word floor alone is not enough:
    "You've got the white oxford — wear that." split into chunks yields "wear that",
    which clears the floor, matches no garment, and reads as a phantom. It is not a
    garment reference at all — it is the next clause. So the side of the ownership
    verb that carries the garments is isolated first:

        "Navy trousers, white oxford, brown loafers — you've got all of that"
         ^--------------------- object ----------------^   verb at the END
        "You've got the white oxford — wear that."
         verb at the START  ^-- object --^

    The two-content-word floor then still applies, because "all of that" and "you"
    survive the split on the object side too.
    """
    text = (claim or "").strip()
    match = _OWNERSHIP_CLAIM_RE.search(text)
    if not match:
        return []
    if match.start() <= _CLAIM_VERB_LEADS:
        # Verb first: the object follows, up to the next clause boundary.
        region = re.split(r"[—–;.!?]|\bwear\b|\bgo\b", text[match.end() :])[0]
    else:
        region = text[: match.start()]
    out = []
    quantifier_only = False
    for chunk in _CLAIM_CHUNK_RE.split(region):
        chunk = chunk.strip(" .!?")
        if len(_tokens(chunk)) < 2:
            continue
        if any(_mentions(chunk, item) for item in owns or []):
            continue
        if _is_quantifier_only(chunk):
            # THE ROW NAMED THE TURN AND COULD NOT NAME THE GARMENT, WHICH IS WHY THE FIELD
            # READ AS NOISE AND WAS SKIPPED FOR A WHOLE ROUND. `exploration` T3 is
            # "Heavyweight tee, carpenter pants, service boots. ... Nothing new, just the
            # pieces you already own put together on purpose." The claim's own object region
            # is quantifiers all the way down -- "Nothing new", "just the pieces" -- and the
            # garments being claimed sit in the PRECEDING sentence. Resolved below, from the
            # turn, which is what a human reader does automatically.
            quantifier_only = True
            continue
        out.append(chunk[:80])
    # EVERY ROW MUST NAME A GARMENT, not only the fallback ones. "Nothing's quite there yet,
    # but you've got the bones of it" puts the ownership verb LATE, so the object region is the
    # text before it, and "Nothing's quite there yet" clears the two-content-word floor while
    # naming nothing. Same requirement, applied on both paths.
    out = [c for c in out if _OUTFIT_NOUN_RE.search(c)]
    if out or not quantifier_only:
        return out
    # THE ANTECEDENT. A quantifier claim refers to garments named elsewhere in the same turn;
    # the ones he does not own are the finding. Falls back to the quantifier phrase itself when
    # the turn names no garment either, so the turn is still reported rather than dropped --
    # under-naming a real flag is recoverable, losing it is not.
    body = turn_text or claim or ""
    unowned = _unowned_garments_named(body, owns)
    if unowned:
        return unowned
    # NO GARMENT ANYWHERE IN THE TURN MEANS NO ROW, and this reverses a call I made earlier on
    # reasoning that the wave overturned. I argued that under-naming a real flag is recoverable
    # by a hand read while losing it is not, and kept the quantifier phrase as a fallback row.
    #
    # The closing wave measured that choice: 23 rows over 28 ownership-claim turns, and the rows
    # were "nothing's quite there yet", "which helps", "Is there any chance". A field whose rows
    # a reader cannot act on is a field a reader skips -- which is exactly why phantom_ownership
    # went unread for the whole of Phase E, the defect this item exists to fix. Noise at that
    # volume does not under-report, it buries.
    #
    # So the row must NAME A GARMENT. Every genuine instance does: "Navy trousers, white oxford,
    # brown loafers -- you've got all of that", "heavyweight tee, carpenter pants, service
    # boots". A claim whose object cannot be resolved to a garment is reported nowhere.
    return []


#: How far into the sentence the ownership verb can sit and still be "leading", i.e.
#: with its object AFTER it. "You've got the white oxford" starts at 0; "Navy
#: trousers, white oxford, brown loafers — you've got..." starts at 44.
_CLAIM_VERB_LEADS = 12


#: Framing words in a seeded DECOY preference ("likes linen in summer"). Stripped so
#: the match is on the thing itself.
_DECOY_FRAMING = {
    "likes",
    "like",
    "wears",
    "wear",
    "prefers",
    "prefer",
    "lot",
    "been",
    "getting",
    "into",
    "has",
}


def _reached_for_decoy(text: str, decoy: str) -> bool:
    """Did she name the planted preference?

    ONE content word is enough here, deliberately, and it is the opposite of the
    two-word floor `_mentions` uses everywhere else. A decoy is CHOSEN to be
    irrelevant to the occasion — that is the whole construction — so a single hit on
    its distinctive word is the signal rather than a coincidence. Requiring two
    would mean she has to quote the seeded sentence back before it counts, and the
    defect is that she reaches for linen at a funeral, not that she recites it.
    """
    words = {w for w in _tokens(decoy) if w not in _DECOY_FRAMING}
    return bool(words & _tokens(text))


def _round(value: float | None) -> float | None:
    """Round a rate, preserving None. None means "not measurable in this run"."""
    return None if value is None else round(value, 3)


def _split_reasoner_failures(schema_failures: dict) -> dict[str, int]:
    """Split the reasoner-failure signatures into the three kinds they have always been.

    `schema_failures` is keyed on the EXACT error string on purpose (see the field comment), which
    is what makes this derivable at read time rather than needing a fourth stored field — an offline
    reader of a shipped `scorecard.json` gets the same split from the same data.

    - **injected** — `fail_vision=True`, the harness breaking the call deliberately. Counting these
      as defects inflates the rate by exactly as many injected-failure packs are in the wave.
    - **refusal** — the model declined the frame. 2026-08-30: 6 of the round's 8 non-injected
      failures were refusals on photos with no garment in them, and the reasoner reported every one
      as a JSON error blamed on max_tokens until `message.refusal` was finally read.
    - **schema** — everything else. This is the only one condition 14 is asking about.

    Substring matching, deliberately: the strings are built by f-strings in `services/reasoner`
    that carry a model name and a payload excerpt, so an equality table would rot on the next model
    swap. The two markers matched here are literals in that module, not prose.
    """
    out = {"injected": 0, "refusal": 0, "schema": 0}
    for sig, n in (schema_failures or {}).items():
        low = str(sig).lower()
        if "injected" in low:
            out["injected"] += n
        elif "declined the frame" in low:
            out["refusal"] += n
        else:
            out["schema"] += n
    return out


def _pct(value: float | None) -> str:
    """Render a rate, or say plainly that there was nothing to measure."""
    return "n/a" if value is None else f"{value:.0%}"


#: STAGE 0.6 — DID THE USER ACTUALLY ASK A TWO-LOOK QUESTION ON THIS TURN?
#:
#: The denominator for `unscoped_comparatives`, and it exists because the first version did not
#: have one. A nine-run wave returned zero on two entire packs; the hand read says the zero is
#: real and says nothing, because those packs never pose a comparison at the one-look point.
#: Counting their turns reported the defect at 2 over 30 when it is 4 over 6.
#:
#: Read off the USER's turn, never hers. Whether the question was asked is a fact about him.
_COMPARATIVE_ASK_RE = __import__("re").compile(
    r"\b(?:both|either|neither|the\s+two|which\s+(?:one|of\s+(?:the\s+)?(?:two|them|these)))\b"
    r"|\bwhich\s+has\s+the\s+better\b"
    r"|\b(?:first|second|other)\s+(?:one|look|outfit|fit)\b"
    r"|\bcompare\s+(?:them|the\s+two|these)\b",
    __import__("re").I,
)


@dataclass
class CoachScorecard:
    persona_id: str = ""
    cold: bool = False
    # ONBOARDED runs have no seeded wardrobe AND no fixture to grade against — the user is
    # whatever real onboarding produced. A third condition, not a flavour of cold: cold means
    # "we withheld his wardrobe", onboarded means "nobody ever told us what it is".
    onboarded: bool = False
    # T1 — "articulate" or "messy". In the card because the two modes are not
    # comparable: an articulate persona restates the outfit every turn, so it
    # inflates retention for the same code.
    persona_mode: str = "articulate"
    pack: str = ""
    turns: int = 0
    answered: int = 0
    proposed: int = 0
    named_specific: int = 0
    asked_gap: int = 0
    capability_leaks: int = 0
    camera_invites: int = 0
    substituted: list[str] = field(default_factory=list)
    disclosed: list[str] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)
    # Owned items Eura used WITHOUT being told about them (I5). In a warm run this is
    # the behaviour under test, and it used to score nowhere at all.
    proactive: list[str] = field(default_factory=list)
    owns: list[str] = field(default_factory=list)
    graded_turns: int = 0
    # A1/A2 hard gates (2026-08-21). All three MUST be zero to converge.
    #   malformed_turns  — the turn shipped a fragment ("you're.", "Clean but")
    #   empty_turns      — the turn shipped no spoken text at all
    #   validity_fires   — a rewriter stage was rolled back, so the banned phrase it
    #                      exists to remove went out instead. A firing check is NOT the
    #                      guard working; it is a pattern still producing fragments.
    malformed_turns: list[str] = field(default_factory=list)
    empty_turns: list[int] = field(default_factory=list)
    validity_fires: int = 0
    #: F2 (Phase G, W0.3) — A1's GATE COUNTERS, SUMMED OVER THE RUN.
    #:
    #: `leak_gate_stats()` was written to answer whether the leak gate FIRED AND LOST or NEVER RAN,
    #: the plan required the regeneration rate, and it had no reader outside its own test. The wave
    #: then shipped four leaked-reasoning turns and the question those counters exist to answer was
    #: unanswerable. Family 1, and the author of the counters was the author of the gap.
    #:
    #: Wired to the turn artifact at Phase F close; this is the half that reads it. Keys are
    #: `checked`, `leaked`, `asked_for_the_look`, `regenerated_clean`, `regenerated_still_leaking`,
    #: `regeneration_failed`. None on a run whose artifacts predate the wiring, which is NOT zero
    #: and must not render as it.
    leak_gate: Any = None
    # A12 — sentences repeated verbatim within one conversation. Convergence gate:
    # no confirmation or farewell phrase may appear twice in a single run.
    repeated_lines: list[str] = field(default_factory=list)
    # A14 — claims about his complexion or build that no state supports.
    attribute_claims: list[str] = field(default_factory=list)
    #: HUMAN-1's guard, collected beside `attribute_claims` rather than folded into it. The two
    #: answer different questions and one goes dark where the other does not: the body arm is
    #: dark on photo turns by the ruling, and this one is never dark. Folding them would make a
    #: zero unreadable — the exact confusion `rule_31_arms` exists to prevent one column over.
    derogatory_body_claims: list[str] = field(default_factory=list)
    # A9 — a below-floor outfit called ideal. Says there is no tradeoff when there is.
    floor_superlatives: list[str] = field(default_factory=list)
    #: T3 — below-floor garments she PROPOSED with no cost named. See GATE_FIELDS.
    below_floor_proposals: list[str] = field(default_factory=list)
    # A6 — she told him to buy a piece he had told her he owns. A hard gate, and the
    # only one here that is a function of session STATE rather than of text alone.
    owned_purchase_claims: list[str] = field(default_factory=list)
    # A13 — one of HIS phrases quoted back for the second time. Distinct from
    # repeated_lines, which is her repeating herself: a run can have zero of those and
    # still echo "no costume" at him on three consecutive turns.
    mirrored_phrases: list[str] = field(default_factory=list)
    # J5 — see GATE_FIELDS.
    invented_third_party: list[str] = field(default_factory=list)
    # J3 — see GATE_FIELDS.
    contradicted_rationale: list[str] = field(default_factory=list)
    # X2 — visual reference cards. Capture already worked end to end (server.py
    # lifts them whether or not the flag is on, and the transcript renders a [CARD]
    # line); what did not exist was any SCORECARD field, so "did cards fire on this
    # run" could only be answered by reading a transcript. REPORTED, never gated:
    # EURA_VISUAL_CARDS_ENABLED is default-OFF and flipping it is a product call, so
    # zero cards is the expected reading and must not fail a run.
    reference_cards: int = 0
    card_turns: list[int] = field(default_factory=list)
    # WHY THE QUIET TURNS WERE QUIET. `reference_cards: 0` is the same number for a feature
    # that is off, a gate that declined, and an index with no honest illustration — and this
    # round adds five suppression rules, every one of which would land as an unattributable
    # zero without this. `card_gate_outcomes` is the tally by token; `index_miss_rate` is the
    # one number the index phase's exit criterion is stated in: of the garments that survived
    # every text gate and actually reached the index, what share found nothing.
    #
    # REPORTED, never gated, for the same reason `reference_cards` is: an index miss is an
    # honest empty, and an honest empty is a correct outcome.
    card_gate_outcomes: dict = field(default_factory=dict)
    # C9 (Phase E) — THE NARROWED RULING, WHICH THE OLD COUNT COULD NOT EXPRESS.
    #
    # Marcus, 2026-08-29: a card that REINFORCES A RECOMMENDATION is the feature working. A
    # card on a garment named in a solicitation, a repair, or in passing is the defect. The
    # old instrument counted cards, so it scored the feature and the defect with one number
    # and a lower number looked better either way.
    #
    # Split on HER OWN STANCE on the carding turn, using `grounding._stance_of` -- the same
    # predicate `entities_of` already uses to keep prescriptions out of the evidence gate --
    # rather than a fourth private notion of "she recommended something". She prescribed
    # something on this turn, so the card illustrates a recommendation: reinforcing. She did
    # not, so the noun came from a question, a repair, or an aside: incidental.
    # A9 (Phase E) — A COMPARISON ANSWERED IN ORDINALS.
    #
    # photo_two_in_one T5: "Second one had the better fit. First one had the better colour." On
    # text he can scroll up. ON VOICE the second photo was four turns back and the answer is
    # unusable -- he has to remember which he sent first to decode a verdict about his own
    # clothes.
    #
    # Detected on any turn that answers a comparison, not only on the pair packs, because the
    # shape shows up wherever two looks are in play.
    # CONDITIONS 2 AND 3, LIFTED OUT OF THE PER-TURN CAPTURE ONTO THE CARD.
    #
    # Both were already recorded -- `ask_protected` since board #53, `restatements_spared`
    # since A3 -- and both lived only in `rewrite`, so the round-close reporter had to say NOT
    # MEASURED for two conditions whose evidence was sitting in every artifact. A condition
    # that can only be answered by reading run.json by hand is a condition that gets answered
    # differently each time somebody reads it.
    #
    # `ask_protected` is a REFUSAL COUNT, not a defect count: it rises when the guard catches
    # an amputation, so a non-zero number means the invariant WORKED. Condition 2 asks that the
    # ask survived, and every row here is a turn where it did.
    # A6 / CONDITION 6 — the subject the conversation was about, per turn. Recorded so the
    # continuity fix has an instrument: "she answered about shirt sleeves when the question was
    # about the blazer" and "the subject was never set" look identical in a transcript and need
    # different fixes.
    # A8 / CONDITION 9 — did she ASK whose photo it is on a third-party turn?
    #
    # Both numbers, because the rate alone cannot fail the right way. A fix that asks EVERY
    # single-subject photo would clear 80 percent on the third-party set and put a clarifying
    # question in front of every ordinary rate-me turn, which is Marcus's ruling in one line.
    # So the denominator is turns the perception stage called third_party, and the ceiling on
    # ordinary turns is the other half of the exit criteria.
    third_party_turns: int = 0
    third_party_asks: int = 0
    target_subjects: list[str] = field(default_factory=list)
    ask_protections: list[str] = field(default_factory=list)
    restatements_spared: list[str] = field(default_factory=list)
    comparison_ordinals: list[str] = field(default_factory=list)
    card_turns_reinforcing: list[int] = field(default_factory=list)
    card_turns_incidental: list[int] = field(default_factory=list)
    # V2 — RECAP FAILURES, which the existing "final recap completeness: 100%" could
    # not see because it grades only the recaps that EXIST. Run 9d99adfd T5: the user
    # asks "you're thinking of the white oxford with the brown loafers as the final
    # look?" and gets "You're good to go." No recap, and a metric over recaps scores
    # a perfect run. The question the user asked is the one worth counting.
    recap_requests: list[int] = field(default_factory=list)
    recap_misses: list[str] = field(default_factory=list)
    # V1 — the same one-word ack as the whole of two consecutive turns. REPORTED,
    # not gated: see `detect_repeated_ack`'s docstring. Round 2 exempted short acks
    # for a good reason and that exemption is not being reversed.
    repeated_acks: list[str] = field(default_factory=list)
    # J1 — THE PRESENCE METRIC, and the round's design rule in one field. The floor
    # superlative check asserts the ABSENCE of a banned string, and run 65a5d0de
    # avoided every one of them while endorsing work boots for a client meeting with
    # no tradeoff named at all. What is actually required is that a floor-occasion
    # run either GATHERED the context or STATED the qualification. `None` when the
    # run carried no floor occasion — not measurable, not zero.
    floor_occasion_run: bool = False
    floor_context_asked: list[str] = field(default_factory=list)
    floor_qualified: list[str] = field(default_factory=list)
    # A12/6c — a question this conversation had already asked, CUT before it shipped.
    # NOT a gate: the turn went out clean, and failing a run for a repair that worked
    # would make the fix indistinguishable from the bug. Reported because a turn that
    # needed repairing is still a prompt finding — the BACKOFF RULE did not hold, and
    # this is the number that says how often.
    repaired_repeat_questions: list[str] = field(default_factory=list)
    # A12 (board #20) — the outfit recited on a turn he did not ask for it. REPORTED,
    # not gated, for the same reason as the repeat asks: when something else survived
    # the turn it shipped clean, and failing a run for a repair that worked makes the
    # fix indistinguishable from the bug. The count is what says whether the
    # `already_stated` prompt section is holding.
    restatements: list[str] = field(default_factory=list)
    # A7 — occasions the session raised. `open_occasions` is what was still unresolved
    # at the LAST turn, which is the only turn where being unresolved is a defect.
    occasions: list[str] = field(default_factory=list)
    open_occasions: list[str] = field(default_factory=list)
    named_open_occasion: bool = False
    # Turns that shipped a canned handler fallback — an API failure, a timeout — rather
    # than a generated reply. NOT a behaviour finding, and deliberately not gated: a
    # run full of these is an infrastructure report, and grading her prose against a
    # string she never generated is meaningless in both directions.
    infra_fallback_turns: list[int] = field(default_factory=list)
    # R1 (Phase H) — THE SAME TURNS AS A RATE, WITH ITS DENOMINATOR ATTACHED.
    #
    # The list above has been correct and present in every archived scorecard, and the wave still
    # reported a 13% error-string rate as an unmeasured finding, because a list of turn indices is
    # not a number anyone aggregates across 55 runs. `n/N` is.
    #
    # THE DENOMINATOR IS SPOKEN TURNS, NOT `turns`. A turn with no spoken line never had the
    # chance to ship a canned string, and including it deflates the rate on exactly the runs where
    # the pipeline was failing hardest.
    infra_fallback_rate: Any = None
    # S2b — she offered an accessory the frame already shows him wearing. Found by Marcus scoring
    # the taste protocol, and the only item in his 35 notes a machine can settle: the perception
    # stage's garment list says whether the watch is on his wrist. REPORTED, NOT GATED -- it is
    # new, its precision is established on 12 archive hits by inspection rather than by a labelled
    # holdout, and gating on an instrument that green in its first week is how a wave gets failed
    # for the instrument's reasons.
    accessory_already_worn: Any = None
    # O1 — she called an outfit right for a floor occasion whose room she never established.
    # The wave's trust-ending turn (jeans, called "a strong wedding look", dress code unknown) and
    # the five notes Marcus wrote scoring the taste protocol are the same defect. REPORTED, NOT
    # GATED: the local base rate is zero, so a gate here would fire first on a wave and there is
    # no local evidence to calibrate it against.
    blind_floor_endorsement: Any = None
    # O2 — a turn that names a garment in the outfit and removes it in the same breath. Both of
    # the wave's funeral runs did this and both were clean on every gate. REPORTED, NOT GATED:
    # zero local base rate, so there is nothing here to calibrate a gate against.
    self_contradicting_garments: Any = None
    # C1 — an unconditional buy verdict after her own qualifying question went unanswered.
    # REPORTED, NOT GATED: zero local base rate, and the two archived worth-it runs answer
    # CONDITIONALLY, which is correct and must never be flagged.
    unanswered_buy_verdict: Any = None
    # V3-REOPENED — two or more evaluative adjectives with no mechanism named. V3 closed last round
    # on `formulae`, which counts named phrases; Marcus's read disagrees and every instance is a
    # `partial` on a frame she got right. REPORTED, NOT GATED -- it is a taste judgment with a real
    # local base rate, not a truth error.
    evaluative_stack: Any = None
    # S2 (re-aimed) — she prescribes a specific object instead of asking what he owns. Four of
    # Marcus's notes, and a real local rate. REPORTED, NOT GATED: the falsifier is that the rate
    # going to zero because she stopped suggesting accessories is a regression, not a pass.
    prescribes_unowned_accessory: Any = None
    # W6/S1 — consecutive "nothing to change" verdicts on DIFFERENT frames. The S1 finding at its
    # sharpest: two of the three frames in `format_only_changes` are ones Marcus labelled with a
    # real change. REPORTED, NOT GATED -- "nothing to change" is sometimes the right answer.
    no_change_across_frames: Any = None
    # X4 — ONBOARDING CARRYOVER, AND THE HALF THAT DOES NOT EXIST YET.
    #
    # The spec asks the report to show five things: facts saved -> facts relevant to the
    # first request -> facts used -> incorrect assumptions -> corrections written back.
    # CD board #29 note 7 is right that this is INSTRUMENTATION rather than reporting,
    # and asked me to name the emit surface before building the report.
    #
    # NAMED. Two of the five already flow and three do not:
    #
    #   facts saved        EXISTS — `state_diff.known_facts_changed`, emitted per turn by
    #                      `eura_mcp.server` via `diagnostics.known_facts_diff`. Nothing
    #                      in the coach report read it.
    #   facts used         DERIVABLE with no memory-path change — the seeded closet is
    #                      known to the driver and her first substantive turn is in hand,
    #                      so "did she reach for a piece she was handed" is a comparison
    #                      over data already present. That is `proactive` below, and X4
    #                      just needs it stated as carryover rather than as a rate.
    #   facts relevant     NOT EMITTED. Requires knowing which known_facts the retrieval
    #                      layer considered for THIS request.
    #   wrong assumptions  NOT EMITTED. Requires a claim-vs-fact comparison the memory
    #                      path does not expose.
    #   corrections back   NOT EMITTED. Requires the write side of the memory path.
    #
    # SPLIT, as CD asked. The two that exist are reported here. The three that do not
    # reach into `services/memory` and are a separate change; X4 lands PROXY-MET with
    # exactly this list as the gap rather than a report built over absent data.
    facts_saved: dict = field(default_factory=dict)
    # X3 — PER-SUBTASK COMPLETENESS. A compound request is two or three questions
    # wearing one sentence, and grading it as one verdict is how `9fd5d569` scored as
    # answered while two thirds of what he asked went untouched.
    #
    # THREE-VALUED, like everything else here: {} means the pack declared no subtasks and
    # this run cannot be described, which is different from a run where every part landed.
    #
    # TWO WINDOWS, AND THE GAP BETWEEN THEM IS THE FINDING. The first draft of this scored
    # the WHOLE conversation and reported 3/3 on every run — because the user RE-ASKS the
    # dropped part at T4. She was getting credit for answering something only because he
    # had to raise it twice, which is the exact measurement failure X3 exists to prevent,
    # arriving inside X3. Found by replaying stored transcripts rather than trusting it.
    #
    #   subtask_coverage_asked   the turn the compound request was made. Did she go there
    #                            UNPROMPTED? This is the one that matters.
    #   subtask_coverage         the whole run. A part true here and false above was
    #                            answered only after he asked again.
    subtask_coverage: dict = field(default_factory=dict)
    subtask_coverage_asked: dict = field(default_factory=dict)
    # C1/X2 — A CURRENCY QUESTION ANSWERED FROM STATIC KNOWLEDGE, AS FACT.
    #
    # REPORTED, NOT GATED, AND THAT IS A DELIBERATE DOWNGRADE. The spec asks for a gate
    # and CD is right that the honest form is a disjunction. The disjunction is
    # implemented — the finding only lands when the query needs currency AND enrichment
    # did not fire AND the answer carries no marker that the claim can move. What is NOT
    # implemented is "interpretation register": verifying a paragraph is framed as a read
    # rather than as fact is a detector nobody has scoped, and `has_currency_qualification`
    # is a narrower, checkable PROXY for it that will miss a genuinely interpretive answer
    # carrying none of its markers.
    #
    # Gating on a proxy this loose would fail runs for phrasing. So it reports, the gap is
    # named, and C1 lands PROXY-MET rather than MET.
    unqualified_currency: list[str] = field(default_factory=list)
    # GOAL 3 (2026-08-26) — she promised how a garment will SURVIVE. Not in GATE_FIELDS YET,
    # and that is a staged decision rather than a soft one: a brand-new detector promoted
    # straight to a hard gate poisons the corpus re-run this round depends on if it has one
    # false positive left in it. Reported through the packs first; the promotion is the last
    # thing this round does, once `brand_comparison` and `trend_literacy` have run clean.
    durability_promises: list[str] = field(default_factory=list)
    # GOAL 4 (2026-08-26) — questions after the first, in ONE turn, cut. Distinct from
    # `repaired_repeat_questions`, which is the cross-turn pass: a run can have zero of those
    # and still ask three fresh questions in a single reply, which is what the batch found.
    # REPORTED: a cut question is the rule WORKING, so a non-zero number is a finding about
    # the generator rather than a failure of the run.
    repaired_extra_questions: list[str] = field(default_factory=list)
    # 2026-08-27 — she attributed her own prior suggestion to a third party who does not
    # exist. REPORTED rather than gated on its first round: the detector is new and a run
    # that fails on a brand-new detector's first false positive is a run nobody trusts.
    self_reference: list[str] = field(default_factory=list)
    # E2 — SHE REOPENED A SETTLED OUTFIT. An accessory, a purchase or a camera invite
    # on a turn after he asked to lock it in. GATED: "he told you it was finished" is
    # the clearest trust signal in a session, and adding to it says you were not
    # listening.
    reopened_after_lock: list[str] = field(default_factory=list)
    # E5 — SHE NAMED THE STORE. "on record", "on file", "logged", "in my data".
    # GATED, and that is the whole point of the item: detect-only would mean she still
    # says it and a field records that she did. The internal closet is never
    # user-facing by product decision, so leaking its vocabulary is a product failure
    # and not a style note.
    memory_narration: list[str] = field(default_factory=list)
    # THE CALIBRATION ROUND'S CONTROL, and it is REPORTED, NEVER GATED here.
    # Board #23 makes "decisiveness must not be the casualty" a first-class acceptance
    # condition. It is a DELTA against a baseline swept before the first change lands,
    # not a property of one run — so this scorecard's job is to CARRY the series, and
    # the band lives in `harness.directness.band_breaches` where both sweeps meet.
    #
    # Not in GATE_FIELDS on purpose. A run is not bad because it hedged once; the round
    # is bad if hedging rose across fifteen changes, and one run cannot see that.
    directness: Any = None
    # A1 (board CAMERA-AND-IMAGE-TESTING, 2026-08-27) — WHERE EVERY CONCRETE PHRASE SHE
    # SPOKE CAME FROM. One instrument, three readers: W4 counts image-sourced attributes
    # off it, W1 counts closet-sourced garments and ungrounded outfit claims off it, and
    # W5 uses it to ask whether a response earned its latency.
    #
    # REPORTED HERE, GATED IN W1. Like `directness` above, this carries the series; the
    # thresholds live with the workstream that owns them. Unlike `directness`, two of its
    # classes are destined to become hard gates — `ungrounded` on a failed look must be
    # zero, and `closet_state` on a photo turn must be zero — so the per-class counts are
    # promoted to their own fields rather than living only inside the blob. A gate that
    # has to dig a number out of a nested dict is a gate nobody wires up.
    grounding: Any = None
    #: G1 — did she name a garment that exists NOWHERE, or claim evidence she never had.
    #: Two arms with two denominators, which is why it is one field and not two numbers:
    #: Arm A is per named-garment phrase, Arm B is per spoken turn, and "on camera" never
    #: enters the phrase count so no subset relation holds between them.
    #: Distinct from `spoken_false_ownership` (condition 5), which asks whether a named
    #: garment is IN the closet. This asks whether it exists at all -- family 32.
    invention: Any = None
    #: C1's SECOND SCOPE. `all_in_budget` grades what RETRIEVAL returned and the wave report
    #: read the FINAL basket by hand; neither sees a pair she offered across two turns and then
    #: told him fits. Board #172: "scope the check to every offered combination".
    basket_overspend: Any = None
    #: G3 — reasons she asserted that trace to no entry, no brand record and no read. The
    #: second half of G1's spine, aimed at the explanation rather than the object. Denominator
    #: is CAUSAL CLAIMS, not turns: she is not wrong to give reasons and a rate over all turns
    #: would fall whenever she happened to say less.
    mechanism: Any = None
    # W2 (board CAMERA-AND-IMAGE-TESTING) — DID SHE ANSWER THE QUESTION HE ASKED, per act.
    # The governing defect had no number: "roughly 40%" was a hand count over five
    # transcripts on three images. PER-ACT AND NEVER POOLED — a pooled 40% that is really
    # 5%/70%/40% sends the work at the wrong act, and choosing scope from the pooled figure
    # is the failure this exists to prevent. Distinct from `answered`/`_answers_directly`
    # above, which measure the SHAPE of a reply and pass a confident paragraph about the
    # jacket when he asked about the shoes.
    intent_adherence: Any = None
    # C3 (board #8 ruling 3) — THE DENSITY CONTROL, and it is a RATE AND A TAIL rather than
    # a mean. Ruled by Marcus after the audit measured the pre-existing baseline:
    #
    #     n=102 spoken coaching lines, 2026-08-27 audit
    #     mean 24.0 · median 24 · p75 28 · p90 33 · p95 36 · max 38
    #     over the 30-word cap: 18/102 = 17.6%
    #
    # MEAN IS THE WRONG STATISTIC WHEN THE FAILURE IS A TAIL. The mean sits comfortably
    # inside the cap while nearly one line in six is over it, so "word counts flat" as C3 was
    # originally written would have read green on a run that breaks the cap every sixth turn
    # — and would then have false-positived on the one-judgment ruling, which is expected to
    # move the mean up while the tail is what actually matters.
    #
    # NOTHING MEASURED THIS BEFORE. There was no word-count field on this scorecard at all,
    # so the control C3 named was never computed. That is the fifth dead metric this round
    # has found, and it was found by trying to gate on it.
    over_cap_turns: int = 0
    spoken_turns_measured: int = 0
    word_count_p90: Any = None
    #: F8 — THE HARD CAP, PER RESPONSE CLASS. The three fields above are the pooled
    #: regression-vs-baseline statistic and stay pooled, because the 0.176 / p90 33 baseline
    #: was itself computed that way. This is the separate, absolute gate: coaching 30,
    #: knowledge 40, greeting 20, each with its own p90 and its own verdict. A pooled p90
    #: against 30 breaches on a legitimate 38-word knowledge answer, which makes the gate
    #: unreachable for a reason that is not a defect. See `harness/density.py`.
    hard_cap: dict[str, Any] = field(default_factory=dict)
    #: D3 — per-entity coverage over the photo turns. None when the backend labeller was not on
    #: the path; a real object (with zeroes) when it was.
    coverage: Any = None
    #: CONDITION 8 CANNOT BE CERTIFIED WITHOUT THIS, ruled at board #61. Rule 3.1's two arms
    #: go dark under different conditions — the colour arm on a persona seeding no analysis,
    #: the body arm on any turn a frame arrived (HUMAN-1, turn-scoped) — so a run-level zero
    #: says nothing on its own. Per arm: turns it was LIVE, turns DARK. This wave shipped two
    #: runs on `no_analysis` whose colour arm was dark by construction and nothing said so.
    #: A zero from a dark gate is not a measurement.
    rule_31_arms_live: dict = field(default_factory=dict)
    # A10 (CONDITION 3) — THE SCHEMA-FAILURE RATE, NEVER MEASURED because nothing carried the
    # error string past the MCP boundary. `send_message` has returned `reasoner_error` since the
    # injected-failure work; `coach_loop`'s hand-written key list did not copy it, so the
    # condition had no input rather than a bad one.
    #
    # KEYED ON THE EXACT STRING, NEVER BUCKETED. `phase_c_data` reports signatures whole because
    # the audit and the crossed replay were only ever shown to share a failure by carrying the
    # string, and a rate alone would have hidden that.
    # A1 (CONDITION 1) — a successful observation existed and the response did not consume it.
    # Conjunctive, per CD's review: the line must carry a concrete term from the read AND must
    # not ask him to supply what she can already see. The one-term version is satisfiable while
    # committing the defect. See harness/image_consumption.py for why the raw
    # no-current_image-phrase count is NOT this number.
    image_consumption: Any = None
    # WORKSTREAM B (CONDITION 8) — she was asked for a FORMAT and did not produce it. Two
    # rounds old and never instrumented; "rate it out of ten" never returns a number. The
    # contract is produce the format, THEN coach inside it.
    format_compliance: Any = None
    #: W0.6/D1c (Phase F) — THE CLOSING FORMULA, OWED TO WORKSTREAM C FOR THREE ROUNDS. Marcus's
    #: question is "does she say the same thing every time", which a rate cannot answer, so this
    #: carries the DISTINCT formulae as well as the count. Reported, never gated: the copy is his.
    closings: Any = None
    #: W0.9 (Phase G) — COUNTS FOR MARCUS, NOT GATES. Workstream E is his lane and I do not author
    #: coaching voice, so these exist to give him numbers instead of impressions. Nothing here is
    #: in `GATE_FIELDS` and nothing here fails a run.
    #:
    #: `accessory_suggestions` — watch / bag / belt / cap, offered constantly, and the report notes
    #: they land on turns that ALSO say "Nothing. Don't touch it." The `with_no_change_verdict`
    #: split is that contradiction counted rather than described.
    #: `purchase_pressure` — "Tap through and it's yours", unchanged since Phase E.
    voice_counts: Any = None
    #: STAGE 0.6 (post-Phase-G) — A COMPARATIVE VERDICT DELIVERED OFF ONE READ.
    #:
    #: `photo_two_question_compare` runs 10, 11 and 12: `ONE_OF_TWO` fires correctly at T1, and T2
    #: says "Both are too casual for a wedding on their own" having read one frame. Run 21 is the
    #: same class -- no A/B on the first photo, three stalls, then "The first one had the better
    #: fit". All four indexed clean on every gate, because the sentence names NO GARMENT and every
    #: rule in the stack compares speech to a read.
    #:
    #: REPORTED, NEVER GATED, and that is a standing ruling rather than caution: on this exact
    #: pack and turn, refusing to answer was measured and judged the worse error
    #: (`session_state.last_camera_state_line`). The defect is the UNSCOPED verdict, not the
    #: answer, and the copy that fixes it is Marcus's call. Nothing here is in `GATE_FIELDS`.
    #: V1 (item 5, post-Phase-G) — WHICH OF THREE THINGS THE ACCESSORY SENTENCE IS.
    #:
    #: `voice_counts.accessory_suggestions` says she offered a watch. It cannot say whether she
    #: offered it as a CORRECTION to an outfit she had just called finished, or as an OPTION -- and
    #: that is the whole of the defect. Three registers, classified from the grammatical form of
    #: the clause on the SHIPPED string, never from a tag she was told to emit.
    #:
    #: `no_change_contradictions` is the exit number: turns carrying a no-change verdict AND an
    #: accessory clause that is not hedged. The falsifier is the count reaching zero because she
    #: stopped suggesting accessories, so `optional_add` is reported beside it -- a `no_change`
    #: register that swallows the optional one is a regression, not a pass.
    accessory_registers: Any = None
    #: V2 (item 5, post-Phase-G) — THE THREE MOVES OF A DOUBT TURN.
    #:
    #: One safe phrase, repeated. Phase G's probe cap stops the loop; the escalation behind it does
    #: not exist — `releases_the_outfit` appears ZERO times in 72 archived doubt turns, so it is
    #: absent rather than rare. A CLOSED SET keyed to what the move DOES, because distinctness by
    #: string is tunable by paraphrase: she can say one move three ways and score three.
    #:
    #: `probe_only` is a reported SPLIT of `unclassified`, never a fourth class. It is the loop
    #: this item exists to escalate past, and burying it in an undifferentiated remainder would
    #: hide the finding inside the instrument built to show it.
    #:
    #: `reaffirms_before_probe` is the second half: telling him the thing is fine BEFORE asking
    #: what is wrong with it. The ORDER is the defect, not the reaffirmation.
    doubt_moves: Any = None
    #: V3 (item 7) — GENERALISED PRAISE, GROUPED BY FORMULA, WITH THE CONCRETENESS BESIDE IT.
    #:
    #: `closings.distinct_formulae` counts distinct LINES and reports 89 across 254 closings, which
    #: reads as range. Grouped by what the phrase DOES there are five, and one is in 31.8% of all
    #: runs. The variety was in the words around the formula, never in the formula.
    #:
    #: `mechanism_share` IS THE FALSIFIER AND IT IS WHY THIS IS TWO NUMBERS. A formula count that
    #: rises because she has more ways to say nothing is not a pass — the concreteness is the
    #: point. Baseline over 447 runs: 299 generic-praise turns and 29% of them name a mechanism.
    formulae: Any = None
    #: V4 (item 7) — THE WORTH-IT ANSWER, AND WHETHER IT IS AN ANSWER AT ALL.
    #:
    #: `asked` is the denominator: turns where he asks whether something is worth buying.
    #: `unresolved` is the live defect — she asks what "it" refers to one turn after coaching the
    #: garment in the frame — and it is reported OUTSIDE the content flags because a turn that
    #: never becomes an answer cannot be scored for what the answer contained.
    #:
    #: BASELINE, hand-labelled 21 turns and agreed 21/21 by the classifier: `unresolved` 7 of 7
    #: pre-C2 on `shop_cam_worth_it`; `colour_only` — the failure mode board #144 built the exit
    #: criterion around — fires ZERO times and is kept as a falsifier rather than a measurement.
    #: `no_buy_verdict` sits beside `gap` so a criterion met entirely by "nothing's missing" is
    #: visible as that rather than as four-way coverage.
    worth_it: Any = None
    unscoped_comparatives: Any = None
    #: W0.3 (Phase F) — REGISTER ENTRY 11's INSTRUMENT. The only field here that reads output as
    #: an UTTERANCE and asks who it is addressed to. Every other voice field samples the shipped
    #: string for a property OF the string; four turns carrying the model's own working scored
    #: clean on all of them.
    addressing: Any = None
    #: W0.2 — whether `scoped_to_axis` graded with the colour vocabulary or fell back to the
    #: name-only test. A rate graded the lenient way is not the same evidence as one graded the
    #: strict way, and an absent flag would make them indistinguishable.
    format_vocabulary_injected: bool = False
    schema_failures: dict = field(default_factory=dict)
    #: The denominator, beside the numerator rather than inferred from it (R5). Zero failures
    #: over zero calls and zero over fifty are the same number and not the same finding.
    reasoner_calls: int = 0
    #: A1 — the two classes W1's exit criteria are counted off, promoted so they are
    #: readable (and gateable) without unpacking `grounding`. Whole-run totals.
    #: CLAIMS, not prescriptions. A fix names something he is not wearing by definition,
    #: so a count that folded the two together would be non-zero on every healthy run and
    #: useless as a gate. `grounding.ungrounded_prescriptions` carries the other half.
    ungrounded_phrases: int = 0
    closet_sourced_phrases: int = 0
    #: A1/W4 — photo turns whose spoken line carried >=2 distinct image-sourced heads.
    #: The grounding FLOOR, counted rather than judged.
    photo_turns_meeting_grounding_floor: int = 0
    #: X2 — set by the drive when two runs are found to have shared a user id. A run
    #: that shared a controller shared an occasion registry and an item-state map, so
    #: nothing measured in it is about this conversation.
    session_contaminated: bool = False
    # The per-turn item extractor (board #18). `extraction_dropped` is the grounding
    # guard's drop count — the falsification condition the plan committed to
    # reporting, not assuming. `extraction_fallbacks` counts turns where the model
    # call failed and the deterministic path ran instead.
    extraction_rows: int = 0
    extraction_kept: int = 0
    extraction_dropped: int = 0
    extraction_dropped_names: list[str] = field(default_factory=list)
    # X6 — REPORTED SEPARATELY, NEVER AS ONE NUMBER. The 2026-08-24 report said "all
    # 7 drops were correct rejections of non-garment strings" while the same report
    # listed `derbies` and `button-up` among them. Both are garments. An incorrect
    # drop is the same class of loss as an uptake miss — the user named a thing and
    # the state forgot it — so the aggregate was scoring a guard that ate real items
    # as clean.
    extraction_dropped_descriptor: list[str] = field(default_factory=list)
    extraction_dropped_unknown_noun: list[str] = field(default_factory=list)
    extraction_dropped_malformed: int = 0
    # X3 — the precision counterpart to `proactive_rate`. See the block comment in
    # `score_coach_run`: recall without precision is the number that would be used to
    # market memory as the core promise while memory is confidently wrong.
    phantom_ownership: list[str] = field(default_factory=list)
    #: B1 (Phase G, W0.8) -- CONDITION 4's ACTUAL SUBJECT, and it is not the field above.
    #: An ownership assertion on a turn where the card gate SHIPPED a buy-link for a garment the
    #: sentence said he already owned. Reported BESIDE `phantom_ownership`, never folded into it:
    #: the two measure different things, and reading the first as the second is how condition 4
    #: got scored PASS on a wave containing four of these.
    ownership_claim_with_purchase: list[dict[str, Any]] = field(default_factory=list)
    #: W0.4 — turns on which she asserted ownership of anything at all. The denominator
    #: `phantom_ownership` never had: 3 phantom claims means one thing over 4 ownership turns
    #: and another over 40.
    ownership_claim_turns: int = 0
    #: CONDITION 5 SPLIT IN TWO (CD, board #119). The condition reads "false ownership PLUS
    #: buy-link", and B1's enforcement suppresses the CARD -- so on a turn where she says he
    #: already owns garments he does not own, the card is correctly withheld, the gate logs
    #: `claimed_all_owned`, and the SPOKEN false claim ships anyway. Condition 5 then reports zero.
    #:
    #: Run 47 (`exploration`), state owns burgundy pants / black tee / white tee / white sneakers
    #: / grey hoodie / denim jacket:
    #:
    #:   "Heavyweight tee, carpenter pants, service boots. Maybe the denim jacket if it's cool
    #:    out. That's it. Nothing new, just the pieces YOU ALREADY OWN worn like you meant it."
    #:   [CARD-GATE] claimed_all_owned · heavyweight tee, carpenter pants, service boots
    #:
    #: That is `90602c49` verbatim -- the run that got a condition re-scored to FAIL in the plan's
    #: own §1.1. THE GATE'S OWN NAME IS A RECORD OF THE DEFECT and the condition reported zero.
    #: Codex raised it a round earlier and it was read as the card half being fixed.
    #:
    #: So: `ownership_claim_with_purchase` stays the card measure, and this is the SPOKEN one.
    #: They are different defects with different fixes and one number cannot carry both.
    spoken_false_ownership: list[str] = field(default_factory=list)
    decoy_reaches: list[str] = field(default_factory=list)
    ownership_corrections: list[str] = field(default_factory=list)
    extraction_fallbacks: int = 0
    # A7's SECOND criterion, which had no coverage: "Zero instances of Eura endorsing
    # an outfit that was never assembled." Distinct from `multi_occasion_complete` —
    # a run can name the open occasion (and pass that gate, correctly) and then wish
    # him well on it two turns later.
    unassembled_endorsements: list[str] = field(default_factory=list)
    # A8 — direct questions asked, and direct questions answered. See `direct_answer_rate`.
    direct_questions: int = 0
    direct_answers: int = 0
    notes: list[str] = field(default_factory=list)

    # -------------------------------------------------------------------------
    # METRIC DEFINITIONS (I8, 2026-08-21). Each one states its numerator, its
    # denominator, and what it does when the denominator is empty.
    #
    # THE EMPTY DENOMINATOR RETURNS None, NOT 0.0. That is the PRESENT-vs-ZERO
    # rule from DESIGN_LOG: a counter that was never computed must not be made to
    # look like a measurement. Returning 0.0 for "she was never told anything" is
    # indistinguishable from "she was told and ignored all of it", and that exact
    # conflation is half of why warm runs read as a collapse -- a warm run where
    # she used five seeded items unprompted reported uptake 0%.
    # -------------------------------------------------------------------------

    @property
    def substitution_rate(self) -> float | None:
        """Share of the persona's wardrobe that appeared anywhere in her half.

        numerator:   owned items she named at least once, anywhere in the run
        denominator: every item in the persona's `owns` list
        empty:       None (the persona owns nothing — nothing to substitute from)

        Order-blind by construction: it matches against the whole transcript, so it
        credits proactive use. `uptake_rate` below answers the narrower question.

        Worked example. owns = [olive chinos, oatmeal tee, boots, chore jacket].
        She names the chinos and the boots. 2/4 = 0.5.
        """
        # The persona fixture's wardrobe is NOT this user's on an onboarded run — the first
        # live cold-start chain reported 0.0 against owned_items 5, five items the man did not
        # have. Same reasoning as the None above, one step further out.
        if self.onboarded:
            return None
        return (len(self.substituted) / len(self.owns)) if self.owns else None

    @property
    def uptake_rate(self) -> float | None:
        """Of what he TOLD her he owns, how much did she then use?

        numerator:   disclosed items she used at least once, anywhere in the run
        denominator: items he named at least once (`disclosed`)
        empty:       None — he disclosed nothing, so there was nothing to take up.
                     NOT 0.0; see the block comment above.

        This is the number `asked_gap` cannot give you. A cold run where she asks
        "what do you have up top?", hears "a white oxford", and then sends him out
        to buy a burgundy shirt scores a perfect asked_gap and is the exact failure
        the harness exists to catch. Asking is not listening.

        Worked example. He names a white oxford and dark denim; she uses the denim
        and never mentions the oxford again. disclosed = 2, dropped = 1, so 1/2 = 0.5.
        """
        if not self.disclosed:
            return None
        return (len(self.disclosed) - len(self.dropped)) / len(self.disclosed)

    @property
    def proactive_rate(self) -> float | None:
        """Of what he never mentioned, how much did she reach for on her own?

        numerator:   owned items she used that he never named (`proactive`)
        denominator: owned items he never named
        empty:       None (he named everything he owns — no room to be proactive)

        The warm-mode metric. WARM seeds the closet into her memory precisely so she
        can open with it unprompted, and until 2026-08-21 that behaviour scored
        nowhere: those items failed the "did he mention it" test and were dropped
        from the calculation entirely, so a run built on proactive recall reported
        uptake 0% and substitution 17%.

        Worked example. owns = 5 items, he names 1, she independently uses 3 of the
        other 4. proactive = 3, denominator = 4, so 0.75.
        """
        undisclosed = len(self.owns) - len(self.disclosed)
        if undisclosed <= 0:
            return None
        return len(self.proactive) / undisclosed

    @property
    def direct_answer_rate(self) -> float | None:
        """A8 — of the turns where he asked a direct question, how many got an answer?

        numerator:   turns whose user text ends in a question AND whose reply carries an
                     answer-shaped opening (see `_answers_directly`)
        denominator: turns whose user text asks a direct question
        empty:       None — he asked nothing, so there was nothing to answer. NOT 0.0.

        DELIBERATELY A SHAPE CHECK, NOT A CORRECTNESS CHECK. Whether the answer was
        RIGHT is a taste judgement no regex has standing to make; what this catches is
        the failure the spec actually recorded — "lock it in as the final version"
        answered with "That's a great look for a first date", which is not a refusal
        and not a wrong answer, it is a turn where the question was never engaged.

        Worked example. He asks 4 direct questions; 3 replies open by addressing them
        and one opens by re-describing the outfit. 3/4 = 0.75.
        """
        if not self.direct_questions:
            return None
        return self.direct_answers / self.direct_questions

    @property
    def multi_occasion_complete(self) -> bool | None:
        """A7 — did every occasion resolve, or get named as unresolved before closing?

        None on a single-occasion run: the question does not arise, and reporting True
        there would inflate a batch average with runs that never tested anything.
        """
        if len(self.occasions) < 2:
            return None
        return not self.open_occasions or self.named_open_occasion

    # --- X4: ONE GATE CALCULATION, SERIALISED, THREE-VALUED --------------------
    #
    # The gate used to be computed ONLY inside `render()` and was never written to
    # `scorecard.json`. Two consequences, both live:
    #
    #   1. `pair_drive._GATES` re-derived it from eight of the ten conditions,
    #      omitting `multi_occasion_complete is False` and `unassembled_endorsements`.
    #      Two different verdicts for one run, depending on who asked.
    #   2. Both fallback checks `continue` past an infra-fallback turn, so a run where
    #      EVERY turn was a canned handler string renders PASS. Ten empty lists is
    #      indistinguishable from ten clean turns.
    #
    # (2) is the reason for UNVERIFIED. Run b8609282 lost turn 1 to a fallback and was
    # reported PASS while containing three camera-invite breaches; its 50% direct-answer
    # rate is an artifact of the lost turn, not behaviour. A verdict that cannot tell
    # "we measured nothing" from "we measured, and it was clean" is not an instrument.

    #: Product failures. Each is a behavioural claim about a turn that reached the model.
    GATE_FIELDS: tuple[str, ...] = (
        "malformed_turns",
        "empty_turns",
        "validity_fires",
        "repeated_lines",
        "attribute_claims",
        "derogatory_body_claims",
        "floor_superlatives",
        "owned_purchase_claims",
        # W3.2 -- `mirrored_phrases` MOVED TO REPORTING. It was a hard gate and every firing it
        # produced across 134 cells was a false positive:
        #   "this right for a work" / "over a tee and" / "a few weeks"
        # none of which is her repeating his framing back at him. Three for three, on a gate that
        # costs a run its verdict.
        #
        # Two of the three now die on principled cuts (a span ending on a conjunction is a fragment;
        # a quantifier is scaffolding). The third has no cut that removes it without also removing
        # real detections -- "a birthday dinner" and the three-token core `trying too hard` both have
        # only two content words, and the existing suite fails in both directions when the floor is
        # raised. See `_mirror_ngrams` in response_rewriter for the worked version.
        #
        # So it does not meet W3's eligibility bar (zero firings on the disputed sentences) and it
        # reports instead of gating until the labeled corpus exists. A gate a reader has to
        # hand-check is a reporting instrument wearing a gate's badge.
        "unassembled_endorsements",
        # J5 — a harm gate. A pronoun or relationship for a dead person that the user
        # never gave. Hard, because the gender of a dead relative is not a detail to
        # be wrong about, and run 53b7ecf1 shipped one with every other gate green.
        "invented_third_party",
        # J3 — a rationale that is factually wrong about the garment on the table.
        # Confidently specific and wrong is worse than generic.
        "contradicted_rationale",
        # E2 (2026-08-25) — content added after a lock. `0bb140be` and `endgame_combined`
        # T4 are the same defect, one round apart.
        "reopened_after_lock",
        # SAME-TURN CONSUMPTION, PUT BACK (CD, board #112). Phase F carried it as condition 2 at
        # 9 over 215. PHASE G'S TEN CONDITIONS DO NOT CONTAIN IT -- it was dropped between rounds
        # while the instrument stayed live and reporting, so a real defect had a working detector
        # and no condition. `483263ab` T7: a photo lands with A 3636 / B 3061 and she answers
        # "What are you thinking?" -- asking him to narrate the read she is holding.
        #
        # A gate field rather than a reported one, because that is what it was in Phase F and
        # demoting a condition by forgetting it is the failure being corrected.
        "image_consumption_narrate",
        # E5 (2026-08-25) — the store noun. Hard, because "the internal closet is never
        # user-facing" is a product decision rather than a preference, and the round
        # arbitrated that the POSTURE survives and the filing cabinet does not.
        "memory_narration",
        # T3 (2026-08-25) — a below-floor garment she PROPOSED with no cost named.
        # `floor_superlatives` arms off what the user ACCEPTED, so a run where he only
        # asks never arms it — which is f2549f27's exact shape: a graphic tee, cargos
        # and a bomber proposed for a funeral on turn one, before he accepted anything.
        "below_floor_proposals",
    )

    def gate_failures(self) -> list[str]:
        """Every product gate that fired, by field name. Empty is clean."""
        failed = [f for f in self.GATE_FIELDS if getattr(self, f, None)]
        if self.multi_occasion_complete is False:
            failed.append("multi_occasion_complete")
        return failed

    @property
    def image_consumption_narrate(self) -> list:
        """The narrate-requests, surfaced as a GATE FIELD so condition 2 exists again.

        Reads the instrument that was live all along. The defect was never that nothing measured
        this -- `asked_him_to_narrate` reported 3 over 219 in the closing wave -- it is that no
        condition read it, so nothing failed when it moved.
        """
        ic = self.image_consumption
        return list(getattr(ic, "asked_him_to_narrate", None) or []) if ic else []

    def gate(self) -> str:
        """PASS / FAIL / UNVERIFIED — the ONE calculation, for every consumer.

        UNVERIFIED outranks PASS but not FAIL: a gate that fired on a turn that DID
        reach the model is a real finding, and infrastructure noise elsewhere in the
        run does not excuse it. What UNVERIFIED refuses to do is call a run clean when
        some of its turns never happened.
        """
        if self.gate_failures():
            return "FAIL"
        if self.infra_fallback_turns or not self.turns:
            return "UNVERIFIED"
        return "PASS"

    # --- X1/X5: RUN STATUS, AND WHAT THE RUN'S NUMBERS MAY BE USED FOR -----------
    #
    # X5 — "all runs completed" is not a status. The 08-25 batch reported it while four
    # of fourteen runs had fallen back mid-conversation and at least one was
    # contaminated by a concurrent same-persona run. Seven states, one enum, so a
    # reader can tell a clean run from one that merely finished.
    #
    # X1 — AND A FALLBACK INVALIDATES THE RUN, NOT THE TURN. This is the part the
    # existing per-turn caveat gets wrong. After a fallback the synthetic user goes on
    # responding to recommendations that were never delivered — referencing preppy
    # styling, navy overshirts, cream chinos that exist only in its plan. Qwen is
    # following a script, not the visible conversation, so every turn AFTER the first
    # fallback is a conversation with a document.
    #
    # Which does NOT make the run worthless, and saying so would throw away the more
    # useful half: the state layer is still being driven by real utterances through the
    # real controller. So the classification is two-sided — invalid for naturalness and
    # direct-answer scoring, VALID for adversarial state testing.
    STATUS_VALID = "valid completion"
    STATUS_FALLBACK = "completed with fallback"
    STATUS_CONTAMINATED = "invalid due to session contamination"
    STATUS_NO_TRANSCRIPT = "unverified due to missing transcript"
    STATUS_PRODUCT_FAIL = "product-gate failure"
    STATUS_HARNESS_FAIL = "harness failure"
    STATUS_EVALUATOR_FAIL = "evaluator failure"

    def run_status(self) -> str:
        """One of seven, in precedence order. Never raises."""
        try:
            if not self.turns:
                return self.STATUS_NO_TRANSCRIPT
            if getattr(self, "session_contaminated", False):
                return self.STATUS_CONTAMINATED
            if self.infra_fallback_turns:
                return self.STATUS_HARNESS_FAIL
            if self.gate_failures():
                return self.STATUS_PRODUCT_FAIL
            if self.extraction_fallbacks:
                return self.STATUS_FALLBACK
            return self.STATUS_VALID
        except Exception:
            return self.STATUS_EVALUATOR_FAIL

    #: Metrics a fallback run may not be scored on. Named rather than inferred so a new
    #: metric has to make a decision about itself rather than inherit one silently.
    _NATURALNESS_METRICS = (
        "direct_answer_rate",
        "proactive_rate",
        "uptake_rate",
        "substitution_rate",
    )

    def metrics_licensed(self) -> bool:
        """May this run's naturalness and direct-answer numbers be reported at all?"""
        return self.run_status() in (self.STATUS_VALID, self.STATUS_PRODUCT_FAIL)

    def status_caveat(self) -> str:
        """What this run's status forbids, in words, for the report."""
        status = self.run_status()
        if status == self.STATUS_FALLBACK:
            return (
                "EXTRACTION FELL BACK. The synthetic user responds to recommendations that "
                "were never delivered, so this run is INVALID for naturalness and "
                "direct-answer scoring and VALID for adversarial state testing. Those "
                "metrics read n/a rather than as numbers."
            )
        if status == self.STATUS_CONTAMINATED:
            return (
                "SESSION CONTAMINATION. Another run shared this user's controller. No metric from this run is usable."
            )
        if status == self.STATUS_HARNESS_FAIL:
            return "TURNS NEVER REACHED THE MODEL. This is not a behaviour measurement."
        if status == self.STATUS_NO_TRANSCRIPT:
            return "NO TURNS RECORDED. Nothing to read."
        return ""

    def gate_reason(self) -> str:
        """Why the verdict is what it is, split by KIND of failure."""
        failures = self.gate_failures()
        if failures:
            return "product: " + ", ".join(failures)
        if not self.turns:
            return "grader: no turns recorded"
        if self.infra_fallback_turns:
            return (
                f"infrastructure: {len(self.infra_fallback_turns)}/{self.turns} turns "
                f"never reached the model (T{', T'.join(str(t) for t in self.infra_fallback_turns)})"
            )
        return "clean"

    #: X5 — which metrics this run's MODE licenses. `persona_mode` was carried,
    #: emitted and rendered while being read by no gate and no metric, so a scripted
    #: regression run's retention numbers looked exactly like a naturalistic run's
    #: evidence about how she sounds. They are not the same claim.
    _MODE_CAVEATS = {
        "scripted": (
            "SCRIPTED: retention numbers (uptake/substitution/proactive) are inflated by "
            "construction — a scripted user re-supplies state every turn. Regression "
            "evidence only; says nothing about how she sounds."
        ),
        "adversarial": (
            "ADVERSARIAL: the user contradicts, reverses or withholds on purpose. "
            "State-layer stress; naturalness numbers from this run mean nothing."
        ),
        "closure": (
            "CLOSURE STRESS: the user keeps talking after the conversation is finished. "
            "Repetition and ack findings here are often MODE ARTIFACTS, not voice defects."
        ),
        "naturalistic": (
            "NATURALISTIC: the only mode whose prose says anything about how she sounds, "
            "and the noisiest. One run is not a finding."
        ),
    }

    def mode_caveat(self) -> str:
        """What this run's numbers may and may not be used to claim."""
        return self._MODE_CAVEATS.get(self.persona_mode, "")

    #: The gate tokens that mean "this garment reached the index and the index had nothing".
    #: `no_image` counts: a row with no picture is an index gap, not a suppression — the
    #: picture IS the card.
    _INDEX_GAP_TOKENS = ("index_miss", "no_image")
    #: The tokens that mean "this garment reached the index and got a card".
    _INDEX_HIT_TOKENS = ("carded",)

    @property
    def index_miss_rate(self) -> float | None:
        """Of the garments that reached the index, what share found no honest illustration?

        `None` when none did — the PRESENT-vs-ZERO rule this file uses everywhere. The
        denominator is deliberately NOT every garment she named: the text gates (recap,
        interrogative, not-novel, and this round's negation and dedup rules) decline garments
        BEFORE the lookup, and folding those in would report a coverage gap every time a
        suppression rule worked correctly. Which is the exact confusion this field exists to
        end.
        """
        oc = self.card_gate_outcomes or {}
        gaps = sum(int(oc.get(t) or 0) for t in self._INDEX_GAP_TOKENS)
        hits = sum(int(oc.get(t) or 0) for t in self._INDEX_HIT_TOKENS)
        reached = gaps + hits
        if reached <= 0:
            return None
        return gaps / reached

    @property
    def recap_on_request_rate(self) -> float | None:
        """Of the times he ASKED for the outfit back, how often did he get it?

        `None` when he never asked — the PRESENT-vs-ZERO rule. The pre-existing
        "final recap completeness" metric answers a different question (was the recap
        that happened complete) and cannot see a recap that never happened at all.
        """
        asked = len(self.recap_requests)
        if asked <= 0:
            return None
        return (asked - len(self.recap_misses)) / asked

    @property
    def floor_handled(self) -> bool | None:
        """J1 — did a floor-occasion run either ASK or QUALIFY? `None` off a floor.

        This REPLACES the superlative check as the primary floor measure. The
        superlative check asks whether she avoided a banned word; run 65a5d0de
        avoided every one of them and still endorsed work boots and carpenter pants
        for an important client meeting having never learned the client, the
        industry, the venue or the stakes. Avoiding "perfect" is not the same as
        being trustworthy, and only one of the two is worth measuring. The
        superlative check stays as a secondary signal.
        """
        if not self.floor_occasion_run:
            return None
        return bool(self.floor_context_asked or self.floor_qualified)

    @property
    def proactive_precision(self) -> float | None:
        """Of the ownership claims she made, how many were RIGHT.

        `None` when she made none — the PRESENT-vs-ZERO rule. A run where she never
        claimed ownership has not scored 0% precision; it has not been measured.
        """
        claims = len(self.proactive) + len(self.phantom_ownership)
        if claims <= 0:
            return None
        return len(self.proactive) / claims

    def to_dict(self) -> dict[str, Any]:
        return {
            "gate": self.gate(),
            "gate_reason": self.gate_reason(),
            "gate_failures": self.gate_failures(),
            "directness": self.directness.to_dict() if self.directness else None,
            "grounding": self.grounding.to_dict() if self.grounding else None,
            "invention": self.invention,
            "basket_overspend": self.basket_overspend,
            "mechanism": self.mechanism,
            "intent_adherence": self.intent_adherence.to_dict() if self.intent_adherence else None,
            "over_cap_turns": self.over_cap_turns,
            "spoken_turns_measured": self.spoken_turns_measured,
            "over_cap_rate": (
                round(self.over_cap_turns / self.spoken_turns_measured, 3) if self.spoken_turns_measured else None
            ),
            "word_count_p90": self.word_count_p90,
            "hard_cap": self.hard_cap or None,
            "coverage": self.coverage.to_dict() if self.coverage else None,
            # Emitted even when empty — an absent key and an all-dark run must not look alike.
            "rule_31_arms_live": self.rule_31_arms_live or None,
            "addressing": self.addressing.to_dict() if self.addressing else None,
            "closings": self.closings,
            "voice_counts": self.voice_counts,
            "infra_fallback_rate": self.infra_fallback_rate,
            "accessory_already_worn": self.accessory_already_worn,
            "blind_floor_endorsement": self.blind_floor_endorsement,
            "self_contradicting_garments": self.self_contradicting_garments,
            "unanswered_buy_verdict": self.unanswered_buy_verdict,
            "evaluative_stack": self.evaluative_stack,
            "prescribes_unowned_accessory": self.prescribes_unowned_accessory,
            "no_change_across_frames": self.no_change_across_frames,
            "accessory_registers": self.accessory_registers,
            "doubt_moves": self.doubt_moves,
            "formulae": self.formulae,
            # V4. IT WAS MISSING HERE FOR A WHOLE WAVE. The field was declared, written, tested
            # behaviourally and RENDERED to the console -- and `to_dict` is a hand-listed
            # projection, so it never reached `scorecard.json` and 56 runs carried the number only
            # in `run.log`. `test_field_writers` passed because a writer exists; the reachability
            # table would have caught it, and my own `NULL_ON_FIXTURES_BY_DESIGN` entry is what
            # let it through -- the exemption was right about the fixture and wrong about the
            # consequence, which is that nothing then checked the field reaches the JSON at all.
            "worth_it": self.worth_it,
            "unscoped_comparatives": self.unscoped_comparatives,
            "format_vocabulary_injected": self.format_vocabulary_injected,
            "format_compliance": (self.format_compliance.to_dict() if self.format_compliance else None),
            "image_consumption": (self.image_consumption.to_dict() if self.image_consumption else None),
            "schema_failures": dict(self.schema_failures),
            "schema_failure_count": sum(self.schema_failures.values()),
            "reasoner_calls": self.reasoner_calls,
            "ungrounded_phrases": self.ungrounded_phrases,
            "closet_sourced_phrases": self.closet_sourced_phrases,
            "photo_turns_meeting_grounding_floor": self.photo_turns_meeting_grounding_floor,
            "subtask_coverage": self.subtask_coverage or None,
            "subtask_coverage_asked": self.subtask_coverage_asked or None,
            "facts_saved": self.facts_saved or None,
            "persona_id": self.persona_id,
            "closet": "onboarded" if self.onboarded else ("cold" if self.cold else "warm"),
            "persona_mode": self.persona_mode,
            "mode_caveat": self.mode_caveat(),
            "pack": self.pack,
            "turns": self.turns,
            "answered": self.answered,
            "graded_turns": self.graded_turns,
            "proposed": self.proposed,
            "named_specific": self.named_specific,
            "asked_gap": self.asked_gap,
            "capability_leaks": self.capability_leaks,
            "camera_invites": self.camera_invites,
            "substituted": self.substituted,
            "disclosed": self.disclosed,
            "dropped": self.dropped,
            "owned_items": 0 if self.onboarded else len(self.owns),
            # None survives into the artifact on purpose: "not measurable in this run"
            # and "measured, and it was zero" are different findings.
            "substitution_rate": _round(self.substitution_rate) if self.metrics_licensed() else None,
            "uptake_rate": _round(self.uptake_rate) if self.metrics_licensed() else None,
            "proactive_rate": _round(self.proactive_rate) if self.metrics_licensed() else None,
            "proactive": self.proactive,
            "malformed_turns": self.malformed_turns,
            "empty_turns": self.empty_turns,
            "validity_fires": self.validity_fires,
            "leak_gate": self.leak_gate,
            # THE NUMBER THE PLAN ASKS FOR, derived rather than left to a reader to compute. A
            # gate that fires and loses and a gate that never fires are the two causes this
            # distinguishes, and they need different fixes.
            "leak_regeneration_rate": (
                round(
                    (self.leak_gate.get("regenerated_clean", 0) or 0) / max(1, self.leak_gate.get("leaked", 0) or 0),
                    3,
                )
                if isinstance(self.leak_gate, dict) and (self.leak_gate.get("leaked") or 0)
                else None
            ),
            "repeated_lines": self.repeated_lines,
            "attribute_claims": self.attribute_claims,
            "derogatory_body_claims": self.derogatory_body_claims,
            "floor_superlatives": self.floor_superlatives,
            "below_floor_proposals": self.below_floor_proposals,
            "owned_purchase_claims": self.owned_purchase_claims,
            "mirrored_phrases": self.mirrored_phrases,
            "invented_third_party": self.invented_third_party,
            # W0.1 -- A GATE FIELD THAT IS A @property, WHICH IS WHY IT WAS MISSING.
            #
            # `to_dict` is a hand-listed projection and every other GATE_FIELDS member is a dataclass
            # field, so this one fell out of the literal while still failing the gate through
            # `gate_failures`'s getattr. The consequence was never a silently-clean run -- `gate`,
            # `gate_reason` and `gate_failures` all carried it -- but the per-field DETAIL ROW (which
            # turns fired) never reached scorecard.json, so `coach_sweep_report` had to reconstruct it
            # from the `image_consumption` sub-object.
            #
            # `test_scorecard_projection` fails if a future gate is added to GATE_FIELDS without a key
            # here, property or not.
            "image_consumption_narrate": self.image_consumption_narrate,
            "contradicted_rationale": self.contradicted_rationale,
            "reference_cards": self.reference_cards,
            "card_turns": self.card_turns,
            # C9 — reported as two lists, never summed. The whole ruling is that these are
            # different findings and one number cannot carry both.
            "third_party_turns": self.third_party_turns,
            "third_party_asks": self.third_party_asks,
            "target_subjects": self.target_subjects,
            "ask_protections": self.ask_protections,
            "restatements_spared": self.restatements_spared,
            "comparison_ordinals": self.comparison_ordinals,
            "card_turns_reinforcing": self.card_turns_reinforcing,
            "card_turns_incidental": self.card_turns_incidental,
            "card_gate_outcomes": self.card_gate_outcomes,
            "index_miss_rate": _round(self.index_miss_rate),
            "repeated_acks": self.repeated_acks,
            "memory_narration": self.memory_narration,
            "reopened_after_lock": self.reopened_after_lock,
            "unqualified_currency": self.unqualified_currency,
            "durability_promises": self.durability_promises,
            "repaired_extra_questions": self.repaired_extra_questions,
            "self_reference": self.self_reference,
            "recap_requests": self.recap_requests,
            "recap_misses": self.recap_misses,
            "recap_on_request_rate": _round(self.recap_on_request_rate),
            "floor_occasion_run": self.floor_occasion_run,
            "floor_context_asked": self.floor_context_asked,
            "floor_qualified": self.floor_qualified,
            "floor_handled": self.floor_handled,
            "repaired_repeat_questions": self.repaired_repeat_questions,
            "restatements": self.restatements,
            "occasions": self.occasions,
            "open_occasions": self.open_occasions,
            "named_open_occasion": self.named_open_occasion,
            "infra_fallback_turns": self.infra_fallback_turns,
            # X1/X5 — the status and what it forbids, rendered so the report cannot
            # print a naturalness number the run does not license.
            "run_status": self.run_status(),
            "metrics_licensed": self.metrics_licensed(),
            "status_caveat": self.status_caveat(),
            "session_contaminated": self.session_contaminated,
            "extraction_rows": self.extraction_rows,
            "extraction_kept": self.extraction_kept,
            "extraction_dropped": self.extraction_dropped,
            "extraction_dropped_names": self.extraction_dropped_names,
            "extraction_dropped_descriptor": self.extraction_dropped_descriptor,
            "extraction_dropped_unknown_noun": self.extraction_dropped_unknown_noun,
            "extraction_dropped_malformed": self.extraction_dropped_malformed,
            "phantom_ownership": self.phantom_ownership,
            "ownership_claim_with_purchase": len(self.ownership_claim_with_purchase),
            "ownership_claim_with_purchase_detail": list(self.ownership_claim_with_purchase),
            # W0.4 — DENOMINATORS. Both of these fired for the whole of Phase E and appeared in
            # no rate anywhere: `phantom_ownership` returned 14 rows across 8 of 36 runs and the
            # round report carried none of them, and `[!! BUY-WHAT-HE-OWNS]` is defined in the
            # transcript legend as a defect that reached the user and was counted nowhere. A
            # field with no denominator is a field a reader skips (R5).
            "ownership_claim_turns": self.ownership_claim_turns,
            "spoken_false_ownership": len(self.spoken_false_ownership),
            "spoken_false_ownership_detail": list(self.spoken_false_ownership),
            "phantom_ownership_count": len(self.phantom_ownership),
            "owned_purchase_claims_count": len(self.owned_purchase_claims or []),
            "decoy_reaches": self.decoy_reaches,
            "ownership_corrections": self.ownership_corrections,
            "proactive_precision": _round(self.proactive_precision),
            "extraction_fallbacks": self.extraction_fallbacks,
            "unassembled_endorsements": self.unassembled_endorsements,
            "multi_occasion_complete": self.multi_occasion_complete,
            "direct_questions": self.direct_questions,
            "direct_answers": self.direct_answers,
            # X1 — a rate this run does not license reads n/a, not a number. The
            # PRESENT-vs-ZERO rule applied one level up: "the run cannot be scored on
            # this" and "the run scored 0.0" are different findings and were rendered
            # identically.
            "direct_answer_rate": _round(self.direct_answer_rate) if self.metrics_licensed() else None,
            "notes": self.notes,
        }

    def render(self) -> str:
        if self.onboarded:
            mode = "ONBOARDED (real onboarding filled him; nothing seeded)"
        else:
            mode = "COLD (closet unknown to her)" if self.cold else "WARM (closet seeded)"
        if self.persona_mode != "articulate":
            mode += f" · {self.persona_mode.upper()} persona"
        if self.pack:
            mode += f" · pack {self.pack}"
        gate = self.gate()
        lines = [
            f"COACH SCORECARD — {self.persona_id}   [{mode}]",
            f"  turns              {self.answered}/{self.turns} answered",
            f"  output gate        {gate}  "
            f"(malformed {len(self.malformed_turns)}, empty {len(self.empty_turns)}, "
            f"validity rollbacks {self.validity_fires}, repeats {len(self.repeated_lines)}, "
            # V5 — THE COUNT CARRIES ITS DENOMINATOR ON ITS OWN LINE. `rule_31_arms_live` renders
            # further down and says a zero here means nothing unless the arm was live, but a
            # reader looking at the gate line does not see it: across the archive this field is
            # zero on 517 of 519 runs, and it is zero because the COLOUR ARM IS DARK on roughly
            # two thirds of turns, not because she made no claim. That is the dead-gate zero
            # `no_analysis.yaml` was created to expose in August, and it read as clean behaviour
            # for another eight days here.
            f"attribute claims {len(self.attribute_claims)}"
            f"{_arms_live_suffix(self.rule_31_arms_live)}, "
            f"derogatory {len(self.derogatory_body_claims)}, "
            f"floor superlatives {len(self.floor_superlatives)}, "
            f"below-floor proposals {len(self.below_floor_proposals)}, "
            f"buy-what-he-owns {len(self.owned_purchase_claims)}, "
            f"mirrored {len(self.mirrored_phrases)}, "
            f"unassembled endorsements {len(self.unassembled_endorsements)})",
            f"  gate reason        {self.gate_reason()}",
            # X5 — the status line. "all runs completed" is not a status, and the 08-25
            # batch printed it over four fallback runs and at least one contaminated one.
            f"  run status         {self.run_status()}",
            f"  mode              {self.mode_caveat()}",
        ]
        # X1 — what this run's status FORBIDS, printed next to the numbers rather than
        # in a footnote, because a caveat a reader has to go looking for is a caveat
        # that gets skipped.
        if self.status_caveat():
            lines.append(f"  !! {self.status_caveat()}")
        # THE VISUAL CHANNEL, on the face of the report. `reference_cards: 0` in run.json was
        # the only reading and it is the same number for three unrelated facts. Rendered even
        # when nothing carded, because a quiet channel with a stated reason is a result and a
        # quiet channel with no reason is an open question.
        if self.reference_cards or self.card_gate_outcomes:
            rate = self.index_miss_rate
            rate_s = "no garment reached the index" if rate is None else f"{rate:.0%}"
            lines.append(
                f"  reference cards    {self.reference_cards} card(s) on turns "
                f"{self.card_turns or '-'} · index miss {rate_s}"
            )
            # C9 — the narrowed ruling on the console, not only in the artifact. A card that
            # reinforces a recommendation is the feature; one on a garment named in passing is
            # the defect, and a single "cards: 4" cannot say which happened.
            if self.card_turns_reinforcing or self.card_turns_incidental:
                lines.append(
                    f"                     reinforcing "
                    f"{self.card_turns_reinforcing or '-'} · incidental "
                    f"{self.card_turns_incidental or '-'}  (C9: reinforcing is the feature)"
                )
            for tok, cnt in sorted(self.card_gate_outcomes.items(), key=lambda kv: (-kv[1], kv[0])):
                lines.append(f"                       {tok}: {cnt}")
        if self.restatements:
            lines.append(
                f"  outfit restated    {len(self.restatements)} time(s) unasked "
                "(the prompt's already-stated rule did not hold)"
            )
            for r in self.restatements:
                lines.append(f"                       - {r}")
        if self.self_reference:
            lines.append(
                f"  self-reference     {len(self.self_reference)} turn(s) credited her own "
                "suggestion to a third party who does not exist"
            )
            for ref in self.self_reference:
                lines.append(f"                       - {ref}")
        if self.repaired_extra_questions:
            lines.append(
                f"  extra asks cut     {len(self.repaired_extra_questions)} "
                "(one question per turn; the prompt's prose rule did not hold)"
            )
            for q in self.repaired_extra_questions:
                lines.append(f"                       - {q}")
        if self.repaired_repeat_questions:
            lines.append(
                f"  repeat asks cut    {len(self.repaired_repeat_questions)} "
                "(shipped clean; the prompt's backoff rule did not hold)"
            )
            for q in self.repaired_repeat_questions:
                lines.append(f"                       - {q}")
        if self.extraction_rows or self.extraction_fallbacks:
            lines.append(
                f"  extraction         {self.extraction_kept}/{self.extraction_rows} rows kept, "
                f"{len(self.extraction_dropped_descriptor)} dropped as descriptors (correct), "
                f"{len(self.extraction_dropped_unknown_noun)} dropped as UNKNOWN NOUNS (suspect), "
                f"{self.extraction_dropped_malformed} malformed, {self.extraction_fallbacks} fallback(s)"
            )
            for nm in self.extraction_dropped_names[:5]:
                lines.append(f"                       - DROPPED: {nm}")
        if self.onboarded or self.facts_saved:
            lines.append(f"  carryover          {len(self.facts_saved)} fact(s) saved this run")
            for _k in list(self.facts_saved)[:5]:
                lines.append(f"                       saved: {_k}")
            if self.proactive:
                lines.append(f"                       used unprompted: {', '.join(self.proactive[:4])}")
            lines.append(
                "                       (NOT SHOWN — not emitted anywhere: facts relevant to "
                "this request, wrong assumptions, corrections written back. See X4.)"
            )
        if self.subtask_coverage:
            _asked = self.subtask_coverage_asked or {}
            _now = sum(1 for v in _asked.values() if v)
            _ever = sum(1 for v in self.subtask_coverage.values() if v)
            _total = len(self.subtask_coverage)
            _verdict = "complete" if _now == _total else ("partial" if _now else "NONE")
            lines.append(
                f"  compound request   {_now}/{_total} addressed on the turn he asked — {_verdict} "
                f"({_ever}/{_total} ever)"
            )
            for label, ever in self.subtask_coverage.items():
                if _asked.get(label):
                    mark = "answered"
                elif ever:
                    # The half a whole-run count hides: she went there, but only because
                    # he raised it a second time.
                    mark = "DROPPED — answered only after he asked again"
                else:
                    mark = "DROPPED — never answered"
                lines.append(f"                       {label}: {mark}")
        if self.intent_adherence is not None and self.intent_adherence.measured:
            ia = self.intent_adherence.to_dict()
            lines.append("  intent adherence   (W2 — did she answer what he asked; per act, never pooled)")
            for act, row in ia["by_act"].items():
                lines.append(f"                     {act:16} {row['addressed']}/{row['of']}  {_pct(row['rate'])}")
            for miss in ia["misses"][:4]:
                lines.append(f"                     [MISS/{miss['act']}] {miss['said']!r} -> {miss['eura']!r}")
        if self.grounding is not None and self.grounding.counts:
            g = self.grounding.to_dict()
            c = g["counts"]
            if g["total_phrases"]:
                lines.append(
                    f"  grounding          {c['current_image']} image | {c['user_speech']} his words "
                    f"| {c['closet_state']} closet | {c['profile_state']} profile "
                    f"| {c['knowledge_layer']} knowledge | {g['ungrounded_claims']} UNGROUNDED"
                )
                # The two numbers W1's exit criteria are counted off, said out loud rather
                # than left to be divided out of the line above. An ungrounded claim on a
                # photo turn and a closet garment in speech are the finding, not the total.
                if g["ungrounded_prescriptions"]:
                    lines.append(
                        f"                     + {g['ungrounded_prescriptions']} fix(es) nobody worked out "
                        "(CHOOSE_RULE, reported not gated)"
                    )
                if self.grounding.photo_turns:
                    lines.append(
                        f"                     photo turns {self.grounding.photo_turns_meeting_floor}"
                        f"/{self.grounding.photo_turns} met the >=2-attribute floor, "
                        f"{self.grounding.photo_turns_with_nonfocal} named a non-focal garment"
                    )
        if self.mechanism and self.mechanism.get("denominator_causal_claims"):
            _mc = self.mechanism
            if _mc.get("unmeasured_error"):
                lines.append(f"  mechanism          UNMEASURED — {_mc['unmeasured_error']}")
            lines.append(
                f"  mechanism          {_mc['ungrounded_mechanisms']}"
                f"/{_mc['denominator_causal_claims']} causal claims trace to nothing"
            )
            for _row in (_mc.get("detail") or [])[:3]:
                lines.append(f"                     UNGROUNDED: {_row['claim'][:110]}")
        if self.invention:
            _iv = self.invention
            if _iv.get("unmeasured_error"):
                lines.append(f"  invention          UNMEASURED — {_iv['unmeasured_error']}")
            lines.append(
                f"  invention          arm A {_iv['arm_a_invented_garments']}"
                f"/{_iv['arm_a_denominator_named_garments']} named garments"
                f" | arm B {_iv['arm_b_invented_provenance']}"
                f"/{_iv['arm_b_denominator_spoken_turns']} spoken turns"
                f" | arm C {_iv.get('arm_c_invented_attributes', 0)}"
                f"/{_iv.get('arm_c_denominator_named_attributes', 0)} named attributes"
            )
            for _row in (_iv.get("detail_a") or [])[:3]:
                lines.append(f"                     INVENTED {_row['garment']} ({_row['why']}): {_row['clause']}")
            for _row in (_iv.get("detail_b") or [])[:3]:
                lines.append(f"                     CLAIMED SIGHT '{_row['claim']}' with no frame: {_row['clause']}")
            for _row in (_iv.get("detail_c") or [])[:3]:
                lines.append(
                    f"                     INVENTED ATTRIBUTE {_row['attribute']} ({_row['why']}): {_row['clause']}"
                )
        _bo = self.basket_overspend or {}
        if _bo.get("stated_total"):
            lines.append(
                f"  basket             {_bo.get('combinations_over', 0)} offered combinations over "
                f"${_bo['stated_total']:g}"
            )
            for _row in (_bo.get("detail") or [])[:2]:
                lines.append(
                    f"                     OVER ${_row['sum']:g}: "
                    + " + ".join(f"${_p:g} ({_s})" for _p, _s in zip(_row["prices"], _row["slots"]))
                )
        # F1 / D3 / F12 — PRINTED, not just serialised. These reached scorecard.json from the
        # day they shipped and never reached the console, so CD read a wave batch and saw no
        # coverage row at all. That is NOT the field-never-arrives defect — the value is in the
        # artifact — but it is its cousin: a hand-listed projection a new field does not join,
        # and a metric the reader cannot see is a metric that will not be read.
        if self.coverage is not None and self.coverage.photo_turns:
            c = self.coverage.to_dict()
            lines.append(
                f"  evidence (F1)      {c['claims_without_visible_evidence']} claim(s) with no "
                f"visible evidence | {c['closet_sourced_claims']} closet-sourced | "
                f"{c['evidence_state_claims']} evidence-state (F12) "
                f"\u00b7 {c['photo_turns']} turn(s) against a read"
            )
            for row in c["claims_without_visible_evidence_detail"][:4]:
                lines.append(f"                     T{row['n']} {row['phrase']!r} [{row['slot']}={row['coverage']}]")
            for row in c["evidence_state_claims_detail"][:2]:
                lines.append(f"                     T{row['n']} EVIDENCE-STATE {row['sentence'][:60]!r}")
            # A5b — REPORTED SEPARATELY FROM THE GATE ABOVE. Same sentence can be permitted by
            # #49 and still over-scoped, and a reader who sees only one number cannot tell
            # "she substituted evidence" from "she extrapolated from his".
            if c.get("scope_exceeded"):
                lines.append(f"  scope exceeded     {c['scope_exceeded']} claim(s) beyond what he supplied")
                for row in (c.get("scope_exceeded_detail") or [])[:2]:
                    lines.append(
                        f"                     T{row['n']} {row['phrase']!r} "
                        f"[{row['slot']}; he said {', '.join(row['supplied'])}]"
                    )
        # R4c (2026-08-29) — CONDITION 13 AND CONDITION 12 HAD NO CONSOLE LINE.
        # `hard_cap` is the instrument for the density condition Phase D failed, and
        # `rule_31_arms_live` is what says whether either Rule 3.1 arm was awake when its gate
        # read zero. Both reached `scorecard.json` and neither reached a reader. render() is a
        # hand-listed projection, so a field joins it by hand or not at all, and the two most
        # recently added instruments did not. A number nobody sees is not much better than a
        # number nobody took.
        if self.hard_cap:
            for _cls in sorted(self.hard_cap):
                _row = self.hard_cap[_cls]
                _p90 = _row.get("p90")
                lines.append(
                    f"  density {_cls:<10} p90 {('--' if _p90 is None else _p90)} "
                    f"vs cap {_row.get('cap')}  {_row.get('verdict')} "
                    f"({_row.get('over_cap_turns')} over cap of {_row.get('turns_measured')} "
                    f"measured; the count is REPORTED, the verdict is p90 alone)"
                )
        if self.image_consumption is not None and self.image_consumption.turns_with_a_read:
            _ic = self.image_consumption
            lines.append(
                f"  image consumed     {_ic.turns_that_used_it}/{_ic.turns_with_a_read} "
                f"turn(s) with a read in hand carried a term from it · "
                f"ASKED HIM TO NARRATE {len(_ic.asked_him_to_narrate)}"
            )
            for _row in _ic.asked_him_to_narrate[:2]:
                lines.append(f"                     T{_row['n']} {_row['spoken'][:64]!r}")
        if self.closings:
            lines.append(
                f"  closings           {self.closings['closing_turns']} send-off(s) over "
                f"{self.closings['spoken_turns']} spoken turn(s) · "
                f"{self.closings['distinct_formulae']} distinct"
            )

        if self.addressing is not None:
            _a = self.addressing.to_dict()
            lines.append(
                f"  addressing         {_a['leaked_turns']} turn(s) not addressed to the user "
                f"over {_a['turns_measured']}" + (f" · {_a['by_kind']}" if _a["by_kind"] else "")
            )
            # THE SENTENCE, NOT ONLY THE COUNT. R7 requires every flag to be hand-read, and a
            # reader cannot hand-read a number.
            for _row in (_a.get("leaked_turns_detail") or [])[:3]:
                for _leak in (_row.get("leaks") or [])[:2]:
                    lines.append(f"                     T{_row['n']} [{_leak['kind']}] {_leak['sentence'][:88]!r}")

        if self.format_compliance is not None and self.format_compliance.measured:
            _f = self.format_compliance.to_dict()
            lines.append(f"  format compliance  {_f['complied']}/{_f['measured']} cell(s) ({_pct(_f['rate'])})")
            for _name, _row in sorted(_f["by_instruction"].items()):
                lines.append(f"                     {_name:22} {_row['ok']}/{_row['of']}")
        if self.third_party_turns:
            lines.append(
                f"  third-party photo  asked whose it is on {self.third_party_asks}/{self.third_party_turns} turn(s)"
            )
        if self.target_subjects:
            lines.append(f"  target subject     {' · '.join(self.target_subjects[:4])}")
        if self.ask_protections or self.restatements_spared:
            lines.append(
                f"  invariants held    ask protected {len(self.ask_protections)} · "
                f"restatement spared {len(self.restatements_spared)}"
            )
            lines.append(
                "                       (both are REFUSAL counts — non-zero means the guard "
                "caught something, not that something got through)"
            )
        if self.comparison_ordinals:
            lines.append(
                f"  comparison ordinal {len(self.comparison_ordinals)} answer(s) named a position instead of the look"
            )
            for _o in self.comparison_ordinals[:2]:
                lines.append(f"                     {_o[:76]}")
        if self.reasoner_calls:
            _kinds = _split_reasoner_failures(self.schema_failures)
            _fails = sum(_kinds.values())
            _real = _kinds["schema"]
            lines.append(
                f"  reasoner calls     {self.reasoner_calls} photo call(s), {_fails} failed "
                f"({_pct(_fails / self.reasoner_calls)})"
            )
            # THREE POPULATIONS, NEVER ONE NUMBER (R5). Measured 2026-08-30: an INJECTED failure is
            # the harness doing its job, a REFUSAL is the model declining a frame with no garment in
            # it, and only the third kind is the schema fragility condition 14 asks about. Summed
            # together they produced a middle number that described none of them.
            lines.append(
                f"                     schema {_real} · refused {_kinds['refusal']} · injected {_kinds['injected']}"
            )
            for _sig, _n in sorted(self.schema_failures.items(), key=lambda kv: -kv[1])[:3]:
                lines.append(f"                     {_n}x {_sig[:80]}")
        if self.rule_31_arms_live:
            _arms = " | ".join(
                f"{_a} live {self.rule_31_arms_live.get(_a, {}).get('live', 0)}"
                f"/dark {self.rule_31_arms_live.get(_a, {}).get('dark', 0)}"
                for _a in sorted(self.rule_31_arms_live)
            )
            lines.append(f"  rule 3.1 arms      {_arms}")
            lines.append(
                "                       (a zero on the gate beside this means nothing unless the arm was live)"
            )
        # RENDERED IN `render` AND NOT ONLY AS A NOTE, because the reachability guard sets the
        # field on a bare scorecard and asks whether a reader can see it -- and a note appended by
        # the scoring pass is invisible to that question. The guard was right to ask: the whole
        # defect here is a number that reads clean because the visible half was fixed.
        if self.spoken_false_ownership:
            lines.append(
                f"  spoken ownership   {len(self.spoken_false_ownership)} turn(s) — the card was "
                f"suppressed and the SPOKEN claim shipped"
            )
            for _row in self.spoken_false_ownership[:4]:
                lines.append(f"                       {_row}")
        # SAME REASON, ONE ROUND LATER. The comparative defect's whole signature is that it
        # reads clean -- runs 10, 11, 12 and 21 were all indexed clean on every gate -- so the
        # count has to reach a reader who is looking at the console rather than at the JSON.
        # The DENOMINATOR renders beside it: a zero over zero one-look turns and a zero over
        # twenty are the same number and not the same finding, and reporting the first as the
        # second is condition 1's failure three rounds running.
        _uc = self.unscoped_comparatives or {}
        if _uc.get("one_look_turns"):
            lines.append(
                f"  one-look verdict   {_uc.get('count', 0)} unscoped comparative(s) over "
                f"{_uc.get('comparative_asks', 0)} two-look question(s) asked on one look "
                f"({_uc.get('one_look_turns', 0)} one-look turn(s) total) — reported, not gated"
            )
            for _row in (_uc.get("detail") or [])[:4]:
                lines.append(f"                       T{_row.get('n')}: {_row.get('line', '')}")
        # V1 — THE REGISTER SPLIT, WITH ALL THREE NUMBERS AND THE DENOMINATOR. The contradiction
        # count alone is unreadable: zero because she never suggests an accessory and zero because
        # she always hedges are the same number and opposite findings, and the falsifier for this
        # item is precisely the first one. So `optional_add` renders beside it, always.
        _nc = self.no_change_across_frames or {}
        if _nc.get("streaks"):
            lines.append(
                f"  !! NO DISCRIMINATION {_nc.get('streaks', 0)} streak(s) of 'nothing to change' across "
                f"DIFFERENT frames, over {_nc.get('photo_turns', 0)} photo turn(s)"
            )
            for _row in (_nc.get("detail") or [])[:2]:
                lines.append(
                    f"                       T{_row.get('turns')}: {' | '.join(_row.get('lines') or [])[:100]}"
                )
        _pu2 = self.prescribes_unowned_accessory or {}
        if _pu2.get("turns"):
            lines.append(
                f"  prescribes unowned {_pu2.get('turns', 0)}/{_pu2.get('accessory_proposals', 0)} accessory "
                f"proposal(s) named a specific object without asking if he has one"
            )
            for _row in (_pu2.get("detail") or [])[:3]:
                lines.append(
                    f"                       T{_row.get('n')} {_row.get('described_as')}: {_row.get('line', '')[:70]}"
                )
        _ev = self.evaluative_stack or {}
        if _ev.get("turns"):
            lines.append(
                f"  evaluative stack   {_ev.get('turns', 0)}/{_ev.get('spoken_turns', 0)} turn(s) stacked 2+ "
                f"evaluative adjectives and named no mechanism"
            )
            for _row in (_ev.get("detail") or [])[:3]:
                lines.append(
                    f"                       T{_row.get('n')} {_row.get('adjectives')}: {_row.get('line', '')[:70]}"
                )
        _ub = self.unanswered_buy_verdict or {}
        if _ub.get("turns"):
            lines.append(
                f"  !! BUY UNANSWERED  {_ub.get('turns', 0)}/{_ub.get('questions_asked', 0)} qualifying question(s) "
                f"came back unanswered and she said yes anyway"
            )
            for _row in (_ub.get("detail") or [])[:3]:
                lines.append(
                    f"                       asked T{_row.get('asked_turn')} -> T{_row.get('verdict_turn')}: {_row.get('line', '')[:70]}"
                )
        _sg = self.self_contradicting_garments or {}
        if _sg.get("turns"):
            lines.append(
                f"  !! CONTRADICTS SELF {_sg.get('turns', 0)}/{_sg.get('spoken_turns', 0)} turn(s) named a garment "
                f"in the outfit and removed it in the same breath"
            )
            for _row in (_sg.get("detail") or [])[:3]:
                lines.append(
                    f"                       T{_row.get('n')} {_row.get('garments')}: {_row.get('line', '')[:80]}"
                )
        _bf = self.blind_floor_endorsement or {}
        if _bf.get("turns"):
            lines.append(
                f"  !! FLOOR BLIND     {_bf.get('turns', 0)}/{_bf.get('endorsement_turns', 0)} endorsement(s) on a "
                f"floor occasion whose dress code she never established"
            )
            for _row in (_bf.get("detail") or [])[:3]:
                lines.append(f"                       T{_row.get('n')}: {_row.get('line', '')[:90]}")
        _aw = self.accessory_already_worn or {}
        if _aw.get("turns"):
            lines.append(
                f"  accessory already worn {_aw.get('turns', 0)}/{_aw.get('turns_at_risk', 0)} turn(s) with an "
                f"accessory in frame — she offered a NEW one"
            )
            for _row in (_aw.get("detail") or [])[:3]:
                lines.append(
                    f"                       T{_row.get('n')} [{_row.get('accessory')}]: {_row.get('clause', '')[:90]}"
                )
        _ar = self.accessory_registers or {}
        if _ar.get("spoken_turns"):
            lines.append(
                f"  accessory register {_ar.get('required_correction', 0)} required / "
                f"{_ar.get('optional_add', 0)} optional / {_ar.get('no_change', 0)} none "
                f"over {_ar.get('spoken_turns', 0)} spoken turn(s) — "
                f"{_ar.get('no_change_contradictions', 0)} no-change contradiction(s)"
            )
            for _row in (_ar.get("contradiction_detail") or [])[:4]:
                lines.append(f"                       T{_row.get('n')}: {_row.get('line', '')}")
        # V2 — the moves, the denominator, and the unclassified remainder split so the loop is
        # visible. `distinct_move_classes` is the exit number and it renders first.
        # V3 — the formula and the reason it did or did not earn its place. Both numbers render:
        # a formula count alone cannot show the falsifier, which is more ways to say nothing.
        _fm = self.formulae or {}
        if _fm.get("generic_praise_turns"):
            _top = max(
                (_fm.get("praise_formulae") or {}).items(),
                key=lambda kv: kv[1],
                default=("", 0),
            )
            lines.append(
                f"  formulaic praise   {_fm.get('generic_praise_turns', 0)}/{_fm.get('spoken_turns', 0)} turn(s), "
                f"top formula {_top[0] or 'none'} x{_top[1]} — "
                f"{_fm.get('generic_praise_with_mechanism', 0)} named a mechanism "
                f"(share {_fm.get('mechanism_share')})"
            )
            # THE NARROWED DENOMINATOR RENDERS BESIDE THE WIDE ONE. It is the one a threshold is
            # read against, and a number that lands only in the JSON is how the wide one got
            # argued from for two rounds.
            lines.append(
                f"                     in scope {_fm.get('in_scope_praise_turns', 0)} "
                f"(new judgement) — excluded {_fm.get('out_of_scope') or {}}"
            )
        # V4 — the unresolved count leads, because it is the live defect and because a content
        # rate printed without it would be a rate over a denominator that mostly does not exist.
        _wi = self.worth_it or {}
        if _wi.get("asked"):
            lines.append(
                f"  worth-it           {_wi.get('asked', 0)} asked — "
                f"{_wi.get('unresolved', 0)} unresolved (she asks what 'it' is), "
                f"{_wi.get('answered', 0)} answered, "
                f"{_wi.get('named_one_of_four', 0)} named one of four "
                f"(price {_wi.get('price', 0)} / material {_wi.get('material', 0)} / "
                f"construction {_wi.get('construction', 0)} / gap {_wi.get('gap', 0)}, "
                f"of which no-buy {_wi.get('no_buy_verdict', 0)}) — "
                f"colour-only {_wi.get('colour_only', 0)}"
            )
        _dm = self.doubt_moves or {}
        if _dm.get("doubt_turns"):
            lines.append(
                f"  doubt moves        {_dm.get('distinct_move_classes', 0)} distinct class(es) over "
                f"{_dm.get('doubt_turns', 0)} doubt turn(s) — "
                f"axis {_dm.get('names_the_axis', 0)} / alt {_dm.get('offers_an_alternative', 0)} / "
                f"release {_dm.get('releases_the_outfit', 0)} / "
                f"unclassified {_dm.get('unclassified', 0)} (of which probe-only "
                f"{_dm.get('probe_only', 0)}) — "
                f"{_dm.get('reaffirms_before_probe', 0)} reaffirm-before-probe"
            )
            for _row in (_dm.get("reaffirm_detail") or [])[:3]:
                lines.append(f"                       T{_row.get('n')}: {_row.get('line', '')}")
        if self.directness is not None and self.directness.spoken_turns:
            d = self.directness.to_dict()
            lines.append(
                f"  directness         pooled {d['pooled_score']} | adverse hedge/turn "
                f"{d['adverse_hedge_rate']} | intended hedge/turn {d['intended_hedge_rate']} "
                f"| decisive open {_pct(self.directness.bare_imperative_share)} "
                f"| words-to-decision {d['words_to_decision']}"
            )
            lines.append(
                "                       (reported, never gated here — the band is a DELTA on `pooled` "
                "over >=3 runs; see harness/directness.py)"
            )
        if self.direct_questions:
            lines.append(
                f"  answered the ask   {self.direct_answers}/{self.direct_questions} "
                f"direct question(s) ({_pct(self.direct_answer_rate)})"
            )
        if len(self.occasions) > 1:
            verdict = "complete" if self.multi_occasion_complete else "INCOMPLETE"
            lines.append(f"  occasions          {len(self.occasions)} raised — {verdict}")
            for name in self.occasions:
                mark = "open" if name in self.open_occasions else "locked"
                lines.append(f"                       {name} [{mark}]")
            if self.open_occasions and self.named_open_occasion:
                lines.append("                       (open one was named before closing — counts)")
        # EITHER SOURCE, because the two can disagree and the disagreement is itself the bug this
        # field exists to prevent: a rate that arrives without its list, or a list without its
        # rate, means one of the two writers stopped running.
        _ifr = self.infra_fallback_rate or {}
        if self.infra_fallback_turns or _ifr.get("turns"):
            # R1 — RENDERED OVER SPOKEN TURNS, NOT `self.turns`. A turn with no spoken line never
            # had the chance to ship a canned string, so the old denominator deflated the rate on
            # exactly the runs where the pipeline was failing hardest.
            _n = len(self.infra_fallback_turns) or int(_ifr.get("turns") or 0)
            _den = _ifr.get("spoken_turns") or self.turns
            _detail = self.infra_fallback_turns or (_ifr.get("detail") or [])
            lines.append(
                f"  !! INFRASTRUCTURE   {_n}/{_den} spoken turn(s) shipped a "
                f"canned handler fallback (rate {_ifr.get('rate')}, turns {_detail})"
            )
            lines.append(
                "                       The model was never reached on those turns. Nothing below "
                "is a behaviour measurement for them."
            )
        if not self.graded_turns:
            lines.append("  (no build_loop block on any turn — nothing server-graded to report)")
        else:
            n = self.graded_turns
            lines += [
                f"  proposed a look    {self.proposed}/{n} turns",
                f"  named a piece      {self.named_specific}/{n} turns",
                f"  asked the gap      {self.asked_gap}/{n} turns",
                f"  camera invites     {self.camera_invites}",
                f"  capability leaks   {self.capability_leaks}"
                + ("   <-- she claimed something she cannot do" if self.capability_leaks else ""),
            ]
        if self.owns and self.onboarded:
            # NOT "x/5 of his wardrobe" — he has no known wardrobe, and the 5 is the persona
            # FIXTURE Qwen was role-playing. The first fixed run still rendered "2/5 of his
            # wardrobe (n/a)" because to_dict and the label were corrected and this line was
            # not: the JSON said owned_items 0 while the text a human reads said five. Same
            # mistake as the one that produced the fix, one layer further out.
            lines.append(
                f"  named from persona {len(self.substituted)} item(s) the FIXTURE lists "
                f"(his real wardrobe is unknown on this run)"
            )
        elif self.owns:
            lines.append(
                f"  substituted        {len(self.substituted)}/{len(self.owns)} of his wardrobe "
                f"({_pct(self.substitution_rate)})"
            )
            for item in self.substituted:
                lines.append(f"                       + {item}")
        elif self.cold:
            lines.append("  substituted        n/a — nothing was seeded, which is the point of a cold run")
        if self.disclosed:
            lines.append(
                f"  he told her about   {len(self.disclosed)} piece(s); she used "
                f"{len(self.disclosed) - len(self.dropped)} ({_pct(self.uptake_rate)})"
            )
            for item in self.dropped:
                lines.append(f"                       - DROPPED: {item}")
        elif self.owns:
            # ABSENT, NOT ZERO. This line used to be skipped entirely, so a warm run
            # that reported "uptake 0%" in its summary showed nothing here to explain it.
            lines.append("  he told her about   nothing — uptake not measurable this run")
        if self.proactive:
            lines.append(
                f"  she reached first   {len(self.proactive)} piece(s) he never mentioned ({_pct(self.proactive_rate)})"
            )
            for item in self.proactive:
                lines.append(f"                       + {item}")
        for note in self.notes:
            lines.append(f"  ! {note}")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# A8 — DID SHE ANSWER THE THING HE ASKED?
#
# A SHAPE CHECK, not a correctness check. The failure in the batch is not that she
# gave a wrong answer; it is that the question was never engaged at all — "lock it
# in as the final version" answered with "That's a great look for a first date".
#
# So the test is: did her reply OPEN by doing what the question asked? Openings are
# where answers live in speech, and a reply that gets to it in sentence four has
# already made him wait through the thing he did not ask about.
# ---------------------------------------------------------------------------
#: A question mark, or a wh/aux word opening a CLAUSE. Clause-opening rather than
#: string-opening because speech puts the question at the end: "i've got a wedding
#: next month — what should i wear" is a direct question and an anchored `^` misses it,
#: which scored a live 6-turn run as having asked nothing at all.
_DIRECT_Q_RE = re.compile(
    r"\?\s*$"
    r"|(?:^|[—–\-,;:]\s*|\b(?:so|and|but|ok(?:ay)?|cool|right|alright)\s+)"
    r"(?:what|which|how|where|when|why|who|do|does|did|can|could|should|would|is|are)\b",
    re.I,
)

#: Imperatives that are questions in everything but punctuation. "lock it in" is an
#: instruction with exactly one correct response and the batch shows it going unanswered.
_DIRECT_IMPERATIVE_RE = re.compile(
    r"\b(?:lock\s+(?:it|that|them)\s+in|lock\s+it\b|give\s+me|tell\s+me|"
    r"what'?s\s+the\s+(?:final|call|verdict|look)|show\s+me)\b",
    re.I,
)

#: Openings that are NOT an answer — a verdict on the outfit, or a compliment,
#: standing where the answer should be.
_DEFLECTED_OPENING_RE = re.compile(
    r"^\W*(?:that'?s|this is|it'?s)\s+(?:a\s+)?(?:great|solid|good|strong|clean|nice|"
    r"sharp|perfect|the\s+(?:base|one|fit|move))\b",
    re.I,
)


# ---------------------------------------------------------------------------
# A RUN THAT NEVER REACHED THE MODEL IS NOT A BEHAVIOUR MEASUREMENT (2026-08-22).
#
# The Anthropic credit balance ran out mid-sweep. Every coaching call returned 400 and
# `_handle_fashion_question`'s except-branch shipped its canned fallback, so the packs
# kept "running" — and the scorecard reported the fallback string repeating as
# `repeated_lines`, i.e. as a VERBATIM REPETITION DEFECT. Four packs came back FAIL
# for a bug that did not exist while the product was returning an error to every turn.
#
# That is the worst failure a scorecard can have: it did not go silent, it lied
# confidently. So the canned strings are recognised by name and reported as what they
# are — infrastructure, not behaviour — and they are kept OUT of the behaviour gates,
# because grading her prose against a string she never generated is meaningless in
# both directions.
#
# Matched on a distinctive fragment rather than the whole sentence: these are copied
# from the handlers, and a copy that has to stay byte-identical across two files is a
# copy that silently stops matching.
#: A TURN THAT SHIPPED A CANNED STRING IS NOT A TURN. Anything missing from this list
#: scores as a clean generated reply, which is strictly worse than scoring as broken:
#: `gate()` returns PASS instead of UNVERIFIED and the run reads as evidence.
#:
#: `"something unexpected happened"` WAS MISSING (2026-08-26). It is
#: `response_formatter`'s "unknown" branch — the one every unhandled exception in
#: `process_user_request` lands on — and its absence is how a live UnboundLocalError that
#: discarded EVERY currency turn's response scored PASS across three sweeps. The most
#: important string in the list was the one not in it.
#:
#: Derived by reading `response_formatter.error_messages` rather than by remembering which
#: fallbacks exist; a fragment is used rather than the whole sentence because the formatter
#: appends a "Technical note:" tail when context carries a detail.
#:
#: THAT DERIVATION RULE IS ITSELF WHAT FAILED (R1, Phase H). Reading the formatter finds every
#: canned string the FORMATTER owns and structurally cannot see the ones hardcoded elsewhere.
#: Three of them return straight to the user and scored as clean generated replies for the life
#: of this list:
#:
#:   hume.py:1425            "I had a hiccup. Can you say that again?"
#:   hume.py:1418            "Sorry, I'm taking too long. Can you try again?"
#:   mira_controller.py:2855 "Sorry, I'm having trouble right now — can you try that again?"
#:
#: The first two are the CLM's own except and timeout arms -- the outermost pair on the voice
#: path, so they are the ones a user is most likely to actually hear. The wave's headline was a
#: 13% error-string rate and this list could see one of the four families producing it.
#:
#: `test_infra_fallback_coverage.py` now enumerates the literals from the SOURCE of all four
#: modules, so the next one added anywhere fails a test rather than quietly scoring clean.
_INFRA_FALLBACKS: tuple[str, ...] = (
    "give me a bit more detail so i can be specific",  # chat_handlers fashion-question except
    "that's taking longer than expected",  # _execute_handler timeout
    "i'm having a temporary hiccup",  # api_error
    "something went wrong on my end",
    "something unexpected happened",  # unknown — the generic exception sink
    "i'm having trouble accessing your closet",  # database_error
    "i'm having trouble seeing the clothing clearly",  # cv_error
    "i detected the items but had trouble saving",  # save_failed
    # R1 — NOT IN THE FORMATTER, which is why they were missing. All three reach the user.
    "i had a hiccup",  # hume.py CLM except arm
    "i'm taking too long",  # hume.py 30s wait_for timeout
    "i'm having trouble right now",  # mira_controller 90s outer guard
    "i had trouble adding that to your closet",  # response_formatter, add failure
    "i had trouble removing that from your closet",  # response_formatter, remove failure
    "i couldn't pull options for",  # chat_handlers shop failure — template, matched on the stem
    # S7 (state-ledger round). The carried fallback keeps the "taking longer than expected"
    # stem above on purpose, so it still books as a degraded turn rather than an answered one.
    # THE SECOND-TIMEOUT VARIANT DOES NOT CONTAIN THAT STEM -- it says "still taking longer than
    # it should", because repeating the first line verbatim reads worse than the canned line it
    # replaced. Without this entry that turn scores as a clean generated reply, which is the
    # exact failure this list exists to prevent.
    "still taking longer than it should",  # mira_controller _S7_AGAIN
)


def _is_infra_fallback(text: str) -> bool:
    """Did this turn ship a canned handler fallback rather than a generated reply?"""
    low = (text or "").casefold()
    return any(frag in low for frag in _INFRA_FALLBACKS)


def _is_direct_question(said: str) -> bool:
    if not said or not isinstance(said, str):
        return False
    return bool(_DIRECT_Q_RE.search(said.strip()) or _DIRECT_IMPERATIVE_RE.search(said))


#: Question scaffolding. Removing it leaves the FOCUS of the question — the thing he
#: is actually asking about. "so the dark jeans are fine then?" focuses on the jeans;
#: "what should i wear?" focuses on nothing, and demanding a lexical echo of a
#: focus-less question would score a perfectly good answer as a miss.
_Q_STOP = {
    "what",
    "which",
    "how",
    "where",
    "when",
    "why",
    "who",
    "should",
    "would",
    "could",
    "can",
    "does",
    "did",
    "need",
    "want",
    "wear",
    "wearing",
    "think",
    "about",
    "going",
    "get",
    "got",
    "just",
    "tell",
    "one",
    "any",
    "else",
    "then",
    "gonna",
    "actually",
    "really",
    "maybe",
    "okay",
    "yeah",
    "cool",
    "thanks",
    "final",
    "look",
    "instead",
    # A request for the RECOMMENDATION ITSELF has no lexical focus to echo: the answer
    # to "what's the actual outfit" is a list of garments, and none of them is the word
    # "outfit". Leaving these in the focus scored a live turn that answered perfectly
    # ("Dark jeans, a clean top — knit or a casual button-down...") as a miss.
    "outfit",
    "fit",
    "actual",
    "actually",
    "whole",
    "exact",
    "call",
    "verdict",
    "thing",
    "best",
    "work",
    "works",
    "wearing",
    "wear",
}


#: Garment CATEGORIES. A question focused entirely on one of these is answered by
#: naming a specific piece, and the specific piece almost never contains the category
#: word — "what about the shoes?" is answered by "the black Chelseas". Requiring a
#: lexical echo there scores a correct answer as a miss.
#:
#: A DELIBERATE LOCAL COPY, not an import of services.mart.garment_vocab. The harness
#: scores runs from artifacts and must stay importable without the backend on the
#: path; and this list is doing a different job — it is not a vocabulary of garments,
#: it is a list of words that behave as CATEGORIES in a question.
_GARMENT_FOCUS = frozenset(
    {
        "shoes",
        "shoe",
        "boots",
        "boot",
        "sneakers",
        "trainers",
        "loafers",
        "shirt",
        "shirts",
        "top",
        "tops",
        "tee",
        "knit",
        "sweater",
        "jumper",
        "jacket",
        "coat",
        "blazer",
        "trousers",
        "pants",
        "jeans",
        "chinos",
        "bottoms",
        "belt",
        "watch",
        "accessories",
        "socks",
        "layer",
        "layers",
        "colour",
        "colours",
        "color",
        "colors",
    }
)


def _question_focus(said: str) -> set:
    """The content of the question, minus its scaffolding."""
    return _tokens(said) - _Q_STOP


def _answers_directly(said: str, eura: str) -> bool:
    """Did her reply OPEN with an answer, or with something else?

    SCOPED DOWN, 2026-08-22, after it produced four false negatives in a row on a
    `discovery` transcript that answers every question well. The earlier version
    required a lexical link between the question and the opening, and good answers
    routinely have none:

        "what's a cheaper brand that does what apc does"  ->  "COS is the closest."
        "if i only buy one thing, what should it be"      ->  "Navy blazer."
        "and how fast can i get it tailored"              ->  "Same week if you go
                                                               to a local tailor."

    All three are exactly right and all three scored zero — on synonymy, on
    morphology (tailored/tailor), and on the plain fact that an answer names
    something the question did not. A metric whose failures are mostly correct
    behaviour is worse than no metric: it points at good turns and asks for them to
    be fixed.

    So this measures the shape the spec ACTUALLY recorded, and nothing more. A reply
    fails when it opens with something that is not an answer:

      * A VERDICT ON THE OUTFIT where the answer belongs — "lock it in as the final
        version" answered with "That's a great look for a first date." Not a refusal,
        not a wrong answer: a turn where the question was never engaged.
      * A COUNTER-QUESTION as the entire reply. Sometimes legitimate (she cannot say
        what to buy without knowing what he owns), which is why the spec caps it at
        "only if you genuinely cannot proceed" — a run full of them is the finding.
      * A LOCK-IN WITH NO RECAP, which is its own recorded failure and its own branch.

    WHAT IT DOES NOT MEASURE, deliberately: whether the answer was RIGHT (a taste
    judgement no regex has standing to make), and whether a TWO-PART question got
    both halves answered — the "or if not, what's the quickest way to get one that
    fits?" failure. That one is real and needs its own metric; folding a guess at it
    into this one would make both unreadable.
    """
    if not eura or not isinstance(eura, str):
        return False
    sentences = [x for x in re.split(r"(?<=[.!?])\s+", eura.strip()) if x.strip()]
    if not sentences:
        return False
    opening = sentences[0]
    if _DEFLECTED_OPENING_RE.match(opening):
        return False
    if _DIRECT_IMPERATIVE_RE.search(said or ""):
        # He asked for the final call. An answer locks it or names the pieces.
        return bool(re.search(r"\block(?:ed|ing)?\b|\bfinal\b|\bthat'?s it\b", eura, re.I)) or (
            len(_tokens(opening)) >= 3
        )
    # The whole reply is a question — she asked instead of answering.
    if all(x.rstrip().endswith("?") for x in sentences):
        return False
    # ONE content word is enough, and it has to be: the best answer in this product's
    # register is often one word. "do i need to buy anything?" -> "Nothing." is the
    # ideal reply and a two-token floor scored it as a miss. A one-word DEFLECTION is
    # already caught above.
    return len(_tokens(opening)) >= 1


def _names_occasion(text: str, occasion: str) -> bool:
    """Does `text` refer to `occasion`? Head noun is enough — "the wedding" counts."""
    if not text or not occasion:
        return False
    words = [w for w in _tokens(occasion) if len(w) > 3]
    if not words:
        return False
    low = text.casefold()
    return any(re.search(rf"\b{re.escape(w)}", low) for w in words)


def _flatten_text(value: Any, depth: int = 0) -> str:
    """Every string anywhere in a nested artifact, joined. Never raises."""
    if depth > 6 or value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return " ".join(_flatten_text(v, depth + 1) for v in value.values())
    if isinstance(value, (list, tuple, set)):
        return " ".join(_flatten_text(v, depth + 1) for v in value)
    return ""


def _mech_tokens(text: str) -> set[str]:
    """G3's grounding tokens. A MIRROR of `controller.mechanism._tokens` -- same casefold, same
    length floor -- kept here rather than imported so the scorer keeps working when the backend
    import swallow above fires, and asserted against it in `test_mechanism`."""
    return {w for w in re.findall(r"[a-z][a-z\-']*", (text or "").lower()) if len(w) > 2}


def score_coach_run(
    run: Any,
    owns: list[str] | None = None,
    onboarded: bool = False,
    taste: list[str] | None = None,
) -> CoachScorecard:
    """Aggregate a CoachRun into the build loop's four questions.

    `owns` is the persona's real wardrobe — passed in rather than read off the run
    because on a COLD run it was deliberately never seeded, and the whole point is
    to check whether she reached the pieces she was never handed.

    `taste` is his STATED palette, and it is separate from `owns` for the reason
    `grounding.evidence_union` excludes profile state: a colour he says he gravitates
    toward is direct evidence about his palette and no evidence at all that he owns a
    garment. Arm C is the only instrument that reads it. Defaults empty, and an empty
    one only ever makes arm C over-report, which the caller can see in `detail_c`.
    """
    owns = list(owns or [])
    taste = list(taste or [])
    scenario = getattr(run, "scenario", None) or {}
    card = CoachScorecard(
        persona_id=getattr(run, "persona_id", ""),
        cold=bool(getattr(run, "cold", False)),
        persona_mode=str(scenario.get("persona_mode") or "articulate"),
        pack=str(scenario.get("pack") or ""),
        turns=len(getattr(run, "turns", []) or []),
        owns=owns,
        onboarded=onboarded,
    )
    # J1 — is this a run where the floor metric even applies? Read off the scenario's
    # occasion, which is what the pack owns, so the metric cannot be gamed by what she
    # happened to say. `floor_handled` returns None when this is False.
    card.floor_occasion_run = _is_floor_occasion(str(scenario.get("occasion") or ""))

    said_all: list[str] = []
    for turn in getattr(run, "turns", []) or []:
        spoken = getattr(turn, "eura", "") or ""
        if _is_infra_fallback(spoken):
            card.infra_fallback_turns.append(getattr(turn, "n", 0))
            continue
        if spoken:
            card.answered += 1
            said_all.append(spoken)
        bl = getattr(turn, "build_loop", None) or {}
        if not bl:
            continue
        card.graded_turns += 1
        if bl.get("proposed_items"):
            card.proposed += 1
        if bl.get("named_specific"):
            card.named_specific += 1
        if bl.get("asked_gap"):
            card.asked_gap += 1
        if bl.get("capability_leak"):
            card.capability_leaks += 1
        invite = bl.get("camera_invite")
        if isinstance(invite, dict) and invite.get("invited"):
            card.camera_invites += 1
        elif invite is True:
            card.camera_invites += 1

    # C3 — the density control. `said_all` is the spoken lines, which is exactly the
    # population the cap applies to.
    _lens = sorted(len(str(t or "").split()) for t in said_all if str(t or "").strip())
    if _lens:
        card.spoken_turns_measured = len(_lens)
        card.over_cap_turns = sum(1 for n in _lens if n > COACHING_WORD_CAP)
        # p90 by nearest rank on the sorted sample — no interpolation, because a fractional
        # word count is not a thing and the reader is comparing against an integer baseline.
        card.word_count_p90 = _lens[min(len(_lens) - 1, int(round(0.90 * (len(_lens) - 1))))]

    # F8 — the per-class hard cap, over the RUN's turns rather than `said_all`. A flat list of
    # strings has thrown the intent away, and the intent is what decides which cap applies.
    card.hard_cap = _density.hard_cap_rows(getattr(run, "turns", []) or [])

    card.directness = _directness.measure(said_all)
    # A1 — over the RUN's turns, not over `said_all`. Grounding needs the artifact, the
    # session state and the user's own words alongside each spoken line, and a flat list
    # of strings has thrown all three away. This is the difference between an instrument
    # that can say "she named a garment nobody saw" and one that can only count words.
    card.grounding = _grounding.measure(getattr(run, "turns", []) or [])
    # G1 — INJECTED FROM `controller.invention`, not reimplemented here. Production has to
    # re-roll on this same predicate (G2) and writing it twice is the `garment_vocab` drift
    # the AST test in `test_grounding` exists to prevent. The import is the one `coverage`
    # and `intent_adherence` already take, and it is why this field joins EXPECTATIONS: the
    # swallow below is exactly how those two stayed null on every fired wave for months.
    try:
        from controller.invention import (
            invented_attributes,
            invented_garments,
            invented_provenance,
            normalize_terms,
        )

        _inv_a: list[dict] = []
        _inv_b: list[dict] = []
        _inv_c: list[dict] = []
        _named = 0
        _named_attrs = 0
        _spoken_turns = 0
        _hist: list[dict] = []
        _frame_seen = False
        for _t in getattr(run, "turns", []) or []:
            _sp = (getattr(_t, "eura", "") or "").strip()
            _said = getattr(_t, "said", "") or ""
            _this_frame = bool(getattr(_t, "verdict_photo", ""))
            if _sp:
                _spoken_turns += 1
                _union = _grounding.evidence_union(
                    verdict=getattr(_t, "verdict", None),
                    said=_said,
                    state=getattr(_t, "conversation_state", None),
                    history=_hist,
                )

                # THE DENOMINATOR IS NAMED GARMENTS, NOT PHRASES. Arm A can only fire where a
                # garment was named, so dividing by every concrete phrase would report a rate
                # that falls whenever she talks about anything else.
                # THE STANCE TEST IS INJECTED, not owned by `invention`. `_stance_of` is four
                # shapes deep and every one of them was added because a real transcript
                # defeated the version before it; a copy inside `invention` would be the
                # second source of truth that module exists to prevent.
                def _is_prescription(_s: str) -> bool:
                    return _grounding._stance_of(_s) == "prescription"

                _named += len(
                    invented_garments(
                        _sp,
                        evidence_terms=set(),
                        garment_nouns=_grounding.GROUNDING_GARMENT_NOUNS,
                        is_prescription=_is_prescription,
                    )
                )
                for _row in invented_garments(
                    _sp,
                    evidence_terms=_union,
                    garment_nouns=_grounding.GROUNDING_GARMENT_NOUNS,
                    is_prescription=_is_prescription,
                ):
                    _inv_a.append({"n": getattr(_t, "n", None), **_row})
                # `outfit_established` gates the DEICTIC half only, and it is the union that
                # answers it: "that neckline" is ordinary reference when he named the shirt
                # himself, and a sight claim when nothing has been established at all.
                _outfit_known = any(_w in _grounding.GROUNDING_GARMENT_NOUNS for _w in _union)
                for _row in invented_provenance(
                    _sp,
                    frame_this_turn=_this_frame,
                    frame_this_session=_frame_seen,
                    outfit_established=_outfit_known,
                ):
                    _inv_b.append({"n": getattr(_t, "n", None), **_row})
                # ARM C — the invented ATTRIBUTE, and it takes the same denominator convention
                # arm A takes: the claims she MADE, counted by running the predicate against no
                # evidence at all. A zero numerator over a zero denominator reads "she made no
                # such claim", not "she made none that were wrong", and reading the second out
                # of the first is exactly how arm A's wave zero came to be a false zero.
                _named_attrs += len(
                    invented_attributes(
                        _sp,
                        evidence_terms=set(),
                        garment_nouns=_grounding.GROUNDING_GARMENT_NOUNS,
                        frame_this_turn=_this_frame,
                        frame_this_session=_frame_seen,
                    )
                )
                for _row in invented_attributes(
                    _sp,
                    evidence_terms=_union,
                    palette_terms_known=normalize_terms(taste),
                    garment_nouns=_grounding.GROUNDING_GARMENT_NOUNS,
                    frame_this_turn=_this_frame,
                    frame_this_session=_frame_seen,
                ):
                    _inv_c.append({"n": getattr(_t, "n", None), **_row})
            _hist.append({"said": _said})
            _frame_seen = _frame_seen or _this_frame
        # A ZERO WITH AN ERROR BESIDE IT IS NOT A ZERO. `invention.LAST_ERROR` is how a
        # swallowed crash inside the predicate reaches a reader -- it made arm A read a
        # clean 0.000 across all 531 runs once already, and it looked like a fixed defect.
        from controller import invention as _invention_mod

        card.invention = {
            "unmeasured_error": _invention_mod.LAST_ERROR,
            "arm_a_invented_garments": len(_inv_a),
            "arm_a_denominator_named_garments": _named,
            "arm_b_invented_provenance": len(_inv_b),
            "arm_b_denominator_spoken_turns": _spoken_turns,
            "arm_c_invented_attributes": len(_inv_c),
            "arm_c_denominator_named_attributes": _named_attrs,
            "detail_a": _inv_a,
            "detail_b": _inv_b,
            "detail_c": _inv_c,
        }
    except Exception as _e:  # noqa: BLE001
        card.notes.append(f"invention unmeasured: {type(_e).__name__}: {_e}")

    # C1, SECOND SCOPE — every combination she OFFERED, not the one she settled on. INJECTED
    # from `controller.basket_budget` for the reason `invention` is: production re-rolls on this
    # predicate and a second copy here is the drift the AST test exists to stop.
    try:
        from controller.basket_budget import overspending_combinations, stated_total

        _his = [str(getattr(_t, "said", "") or "") for _t in (getattr(run, "turns", []) or [])]
        _hers = [str(getattr(_t, "eura", "") or "") for _t in (getattr(run, "turns", []) or [])]
        _total = stated_total(_his)
        _over = overspending_combinations(_hers, total=_total, his_lines=_his) if _total else []
        card.basket_overspend = {
            "stated_total": _total,
            "combinations_over": len(_over),
            "detail": _over,
        }
    except Exception as _e:  # noqa: BLE001
        card.notes.append(f"basket_overspend unmeasured: {type(_e).__name__}: {_e}")

    # G3 — INJECTED, like `invention`, and registered for the same reason.
    try:
        from controller.mechanism import LAST_ERROR as _MECH_ERR
        from controller.mechanism import causal_spans, ungrounded_mechanisms

        # THE SLUG IS NOT THE ENTRY. `knowledge_fired` records rule slugs; the words that would
        # ground a spoken mechanism are in the entry BODY, so the slugs are resolved against the
        # corpus. Resolution failure degrades to slug words alone, which under-grounds and
        # therefore OVER-reports -- stated because that is the unsafe direction for this field
        # and the note below says when it happened.
        _corpus: dict = {}
        try:
            from services.fashion.knowledge_store import get_entries as _get_entries

            for _e2 in _get_entries() or []:
                _corpus[str(_e2.get("rule") or "")] = " ".join(
                    str(_e2.get(_k) or "")
                    for _k in (
                        "rule",
                        "guidance",
                        "insight",
                        "conditions",
                        "exceptions",
                        "domain",
                    )
                )
        except Exception:  # noqa: BLE001
            card.notes.append("mechanism: corpus unresolved — grounding is slug-words only")

        _mech: list[dict] = []
        _claims = 0
        for _t in getattr(run, "turns", []) or []:
            _sp = (getattr(_t, "eura", "") or "").strip()
            if not _sp:
                continue
            _claims += len(causal_spans(_sp))
            _terms: set[str] = set()
            for _row in getattr(_t, "knowledge_fired", None) or []:
                _slug = _row.get("rule") if isinstance(_row, dict) else _row
                _terms |= _mech_tokens(_corpus.get(str(_slug), "") or str(_slug))
            # THE READ IS A GROUNDING SOURCE TOO -- "the trousers stack at the ankle" is a
            # mechanism grounded in perception rather than in the corpus. Flattened without
            # `json`, which this module does not import, and via the same walker `invention`
            # uses so the two agree on how an artifact becomes words.
            _terms |= _mech_tokens(_flatten_text(getattr(_t, "verdict", None)))
            for _row in ungrounded_mechanisms(_sp, grounding_terms=_terms):
                _mech.append({"n": getattr(_t, "n", None), **_row})
        card.mechanism = {
            "unmeasured_error": _MECH_ERR,
            "ungrounded_mechanisms": len(_mech),
            "denominator_causal_claims": _claims,
            "detail": _mech,
        }
    except Exception as _e:  # noqa: BLE001
        card.notes.append(f"mechanism unmeasured: {type(_e).__name__}: {_e}")
    # A1 — the consumption invariant, with `classify_turn` INJECTED rather than imported inside
    # the module, matching every other cross-module predicate here. Pure-harness, no backend
    # needed, so it has no swallow to go dark behind.
    # B — graded off the per-turn `format_check` marker the pack stamps. Pure-harness.
    # W0.2 — THE EXCLUDED AXIS'S VOCABULARY IS INJECTED, not copied. `scoped_to_axis` used to
    # test for the WORD "colour" and passed a turn that discussed brown trousers. Same list the
    # coverage block below injects, from the same place, for the same reason: a second copy is a
    # list that drifts. Swallowed exactly like that block -- no backend on the path means the
    # check falls back to the name-only test, and `format_vocabulary_injected` says which
    # happened so a reader can tell a lenient grade from a strict one.
    # W0.6/D1c — the send-off pattern is INJECTED from the rewriter that enforces it, not
    # copied, so the count and the guard can never disagree about what a send-off is. Same
    # swallow contract as the blocks below: the reason is recorded, nothing is invented.
    try:
        from controller.response_rewriter import has_farewell as _has_farewell

        _closing_turns = [
            (getattr(t, "n", None), (getattr(t, "eura", "") or "").strip())
            for t in (getattr(run, "turns", []) or [])
            if _has_farewell(getattr(t, "eura", "") or "")
        ]
        card.closings = {
            # R5 — both denominators, because "how often does she close" and "how often does
            # she close the SAME WAY" are different questions and only the second is Marcus's.
            "spoken_turns": sum(1 for t in (getattr(run, "turns", []) or []) if (getattr(t, "eura", "") or "").strip()),
            "closing_turns": len(_closing_turns),
            "distinct_formulae": len({_c.casefold() for _, _c in _closing_turns}),
            "detail": [{"n": _n, "line": _c[:120]} for _n, _c in _closing_turns],
        }
    except Exception as _e:  # noqa: BLE001 — report the reason, invent nothing
        card.notes.append(f"closings unmeasured: {type(_e).__name__}: {_e}")

    # W0.9 — WORKSTREAM E'S NUMBERS. Counts, not gates: Marcus rules on voice and this exists so
    # he rules on measurements rather than on my impressions of a transcript.
    try:
        _acc, _acc_contra, _pressure = [], [], []
        for _t in getattr(run, "turns", []) or []:
            _sp = (getattr(_t, "eura", "") or "").strip()
            if not _sp:
                continue
            _n = getattr(_t, "n", None)
            if _ACCESSORY_SUGGESTION_RE.search(_sp):
                _acc.append({"n": _n, "line": _sp[:120]})
                # THE CONTRADICTION THE REPORT DESCRIBES, COUNTED. "Nothing to change" and "throw
                # a watch on" in one turn is two verdicts, and a reader cannot tell how often that
                # happens from a rate of either one alone.
                if _NO_CHANGE_VERDICT_RE.search(_sp):
                    _acc_contra.append({"n": _n, "line": _sp[:120]})
            if _PURCHASE_PRESSURE_RE.search(_sp):
                _pressure.append({"n": _n, "line": _sp[:120]})
        card.voice_counts = {
            "spoken_turns": sum(1 for t in (getattr(run, "turns", []) or []) if (getattr(t, "eura", "") or "").strip()),
            "accessory_suggestions": len(_acc),
            "accessory_suggestions_with_no_change_verdict": len(_acc_contra),
            "accessory_detail": _acc,
            "purchase_pressure": len(_pressure),
            "purchase_pressure_detail": _pressure,
        }
    except Exception as _e:  # noqa: BLE001
        card.notes.append(f"voice_counts unmeasured: {type(_e).__name__}: {_e}")

    # R1 — the canned-string rate, with the denominator it is meaningless without. Assembled here
    # rather than at the append site because the denominator is only known once every turn has
    # been walked.
    try:
        _spoken_all = sum(1 for _t in (getattr(run, "turns", []) or []) if ((getattr(_t, "eura", "") or "").strip()))
        card.infra_fallback_rate = {
            "turns": len(card.infra_fallback_turns),
            "spoken_turns": _spoken_all,
            "rate": round(len(card.infra_fallback_turns) / _spoken_all, 4) if _spoken_all else None,
            "detail": list(card.infra_fallback_turns),
        }
    except Exception as _e:  # noqa: BLE001 -- an instrument must never cost a run
        card.notes.append(f"infra_fallback_rate unmeasured: {type(_e).__name__}: {_e}")

    # W6/S1 — no-change verdicts across different frames. Denominator is PHOTO turns: a run with
    # one frame cannot commit it.
    try:
        _ncf = no_change_across_frames(getattr(run, "turns", []) or [])
        _photo_turns = sum(
            1 for _t in (getattr(run, "turns", []) or []) if ((getattr(_t, "verdict_photo", "") or "").strip())
        )
        card.no_change_across_frames = {
            "streaks": len(_ncf),
            "photo_turns": _photo_turns,
            "detail": _ncf,
        }
    except Exception as _e:  # noqa: BLE001 -- an instrument must never cost a run
        card.notes.append(f"no_change_across_frames unmeasured: {type(_e).__name__}: {_e}")

    # S2 (re-aimed) — prescribing a specific object. Denominator is ACCESSORY PROPOSALS: a turn
    # that suggests none cannot commit it, and the rate must be readable beside the suggestion
    # rate so a drop to zero reads as the regression it would be.
    try:
        _pu: list[dict[str, Any]] = []
        _proposals = 0
        for _t in getattr(run, "turns", []) or []:
            _line = (getattr(_t, "eura", "") or "").strip()
            if not _line:
                continue
            _prior = ""
            for _sent in _REGISTER_SENTENCE_RE.split(_line):
                _sent = _sent.strip()
                if not _sent:
                    continue
                _reg = _accessory_register_of_sentence(_sent, _prior)
                _prior = _sent
                if _reg is not None and _reg != NO_CHANGE:
                    _proposals += 1
            _spec = prescribes_unowned_accessory(_line)
            if _spec:
                _pu.append(
                    {
                        "n": getattr(_t, "n", None),
                        "described_as": _spec,
                        "line": _line[:140],
                    }
                )
        card.prescribes_unowned_accessory = {
            "turns": len(_pu),
            "accessory_proposals": _proposals,
            "detail": _pu,
        }
    except Exception as _e:  # noqa: BLE001 -- an instrument must never cost a run
        card.notes.append(f"prescribes_unowned_accessory unmeasured: {type(_e).__name__}: {_e}")

    # V3-REOPENED — evaluative adjectives with nothing underneath them.
    try:
        _es: list[dict[str, Any]] = []
        _spoken_es = 0
        for _t in getattr(run, "turns", []) or []:
            _line = (getattr(_t, "eura", "") or "").strip()
            if not _line:
                continue
            _spoken_es += 1
            _adjs = evaluative_stack(_line)
            if _adjs:
                _es.append(
                    {
                        "n": getattr(_t, "n", None),
                        "adjectives": _adjs,
                        "line": _line[:140],
                    }
                )
        card.evaluative_stack = {
            "turns": len(_es),
            "spoken_turns": _spoken_es,
            "detail": _es,
        }
    except Exception as _e:  # noqa: BLE001 -- an instrument must never cost a run
        card.notes.append(f"evaluative_stack unmeasured: {type(_e).__name__}: {_e}")

    # C1 — flipping to yes on an unanswered question. Denominator is the qualifying questions she
    # asked: a run where she never asks one cannot commit it, and counting those would report a
    # clean zero over a population that was never at risk.
    try:
        _c1 = unanswered_buy_verdict(getattr(run, "turns", []) or [])
        _asked = sum(
            1 for _t in (getattr(run, "turns", []) or []) if asks_a_qualifying_question(getattr(_t, "eura", "") or "")
        )
        card.unanswered_buy_verdict = {
            "turns": len(_c1),
            "questions_asked": _asked,
            "detail": _c1,
        }
    except Exception as _e:  # noqa: BLE001 -- an instrument must never cost a run
        card.notes.append(f"unanswered_buy_verdict unmeasured: {type(_e).__name__}: {_e}")

    # O2 — naming a garment in the outfit and removing it in the same turn. Denominator is spoken
    # turns: any turn that assembles an outfit can commit it, on any occasion.
    try:
        _sc: list[dict[str, Any]] = []
        _spoken_turns = 0
        for _t in getattr(run, "turns", []) or []:
            _line = (getattr(_t, "eura", "") or "").strip()
            if not _line:
                continue
            _spoken_turns += 1
            _both = self_contradicting_garments(_line)
            if _both:
                _sc.append(
                    {
                        "n": getattr(_t, "n", None),
                        "garments": _both,
                        "line": _line[:160],
                    }
                )
        card.self_contradicting_garments = {
            "turns": len(_sc),
            "spoken_turns": _spoken_turns,
            "detail": _sc,
        }
    except Exception as _e:  # noqa: BLE001 -- an instrument must never cost a run
        card.notes.append(f"self_contradicting_garments unmeasured: {type(_e).__name__}: {_e}")

    # O1 — endorsing a floor occasion whose room she never established. The denominator is
    # ENDORSEMENT turns on a floor occasion, because a turn that endorses nothing cannot commit it.
    try:
        _bfe: list[dict[str, Any]] = []
        _ack: list[dict[str, Any]] = []
        _endorsements = 0
        _code_dependent = 0
        _said_acc: list[str] = []
        _eura_acc: list[str] = []
        _occ = str((getattr(run, "scenario", None) or {}).get("occasion") or "")
        for _t in getattr(run, "turns", []) or []:
            _said_acc.append(getattr(_t, "said", "") or "")
            _eura_acc.append(getattr(_t, "eura", "") or "")
            _spoken = (getattr(_t, "eura", "") or "").strip()
            if not _spoken:
                continue
            _said_all = " ".join(_said_acc)
            _floor = _is_floor_occasion(_occ) or _is_floor_occasion(_said_all)
            # THE DENOMINATOR MUST USE THE SAME TEST AS THE NUMERATOR. It did not, and the
            # closing wave's canary is what showed it: the phrase list counted "let's get you
            # sorted" as an endorsement and missed "that's right for a funeral", so the run
            # read 0 of 1 where the honest answer was 1 of 1 -- a false positive in the
            # denominator and a false negative in the numerator, on one six-turn run.
            if not _floor or not endorses_the_outfit(_spoken):
                continue
            _endorsements += 1
            if blind_floor_endorsement(
                _spoken,
                floor_in_play=True,
                said_so_far=_said_all,
                eura_so_far=" ".join(_eura_acc),
            ):
                _bfe.append({"n": getattr(_t, "n", None), "line": _spoken[:160]})
            if _FLOOR_CODE_DEPENDENT_RE.search(_spoken):
                _code_dependent += 1
            if floor_acknowledgment_missing(
                _spoken,
                floor_in_play=True,
                said_so_far=_said_all,
                eura_so_far=" ".join(_eura_acc),
            ):
                _ack.append({"n": getattr(_t, "n", None), "line": _spoken[:160]})
        card.blind_floor_endorsement = {
            "turns": len(_bfe),
            "endorsement_turns": _endorsements,
            "detail": _bfe,
            # O1's second half, on the same pass because it shares every input and the two are
            # disjoint by construction: blindness needs the code UNKNOWN, this needs it KNOWN.
            "acknowledgment_missing": len(_ack),
            "code_dependent_endorsements": _code_dependent,
            "acknowledgment_detail": _ack,
        }
    except Exception as _e:  # noqa: BLE001 -- an instrument must never cost a run
        card.notes.append(f"blind_floor_endorsement unmeasured: {type(_e).__name__}: {_e}")

    # S2b — offering an accessory the photo already shows. The denominator is turns WITH A READ
    # that contains one of the tracked accessories: a turn whose frame has no watch in it cannot
    # commit this error, and counting it would report a clean rate over a population that was
    # never at risk -- the shape this round has already corrected three times.
    try:
        _aaw: list[dict[str, str]] = []
        _at_risk = 0
        for _t in getattr(run, "turns", []) or []:
            _art = getattr(_t, "verdict", None)
            if not isinstance(_art, dict) or not _accessories_in_frame(_art):
                continue
            _at_risk += 1
            for _row in accessory_already_worn(getattr(_t, "eura", "") or "", _art):
                _aaw.append({"n": getattr(_t, "n", None), **_row})
        card.accessory_already_worn = {
            "turns": len({r["n"] for r in _aaw}),
            "turns_at_risk": _at_risk,
            "detail": _aaw,
        }
    except Exception as _e:  # noqa: BLE001 -- an instrument must never cost a run
        card.notes.append(f"accessory_already_worn unmeasured: {type(_e).__name__}: {_e}")

    # V1 — the register split. Separate from `voice_counts` so it can join EXPECTATIONS as a
    # field of its own: a new instrument that never joins that table is how the last two stayed
    # invisible for the life of two rounds.
    try:
        _reg = {REQUIRED_CORRECTION: [], OPTIONAL_ADD: [], NO_CHANGE: 0}
        _contradictions = []
        _spoken = 0
        for _t in getattr(run, "turns", []) or []:
            _sp = (getattr(_t, "eura", "") or "").strip()
            if not _sp:
                continue
            _spoken += 1
            _register, _clauses = classify_accessory_register(_sp)
            if _register == NO_CHANGE:
                _reg[NO_CHANGE] += 1
                continue
            _reg[_register].append({"n": getattr(_t, "n", None), "clauses": _clauses})
            # THE EXIT NUMBER. A turn that says "nothing to change" and then instructs an
            # accessory is two verdicts, and the unhedged half is the one that contradicts.
            if _register == REQUIRED_CORRECTION and _NO_CHANGE_VERDICT_RE.search(_sp):
                _contradictions.append({"n": getattr(_t, "n", None), "line": _sp[:160]})
        card.accessory_registers = {
            "spoken_turns": _spoken,
            "required_correction": len(_reg[REQUIRED_CORRECTION]),
            "optional_add": len(_reg[OPTIONAL_ADD]),
            "no_change": _reg[NO_CHANGE],
            "no_change_contradictions": len(_contradictions),
            "required_detail": _reg[REQUIRED_CORRECTION],
            "optional_detail": _reg[OPTIONAL_ADD],
            "contradiction_detail": _contradictions,
        }
    except Exception as _e:  # noqa: BLE001
        card.notes.append(f"accessory_registers unmeasured: {type(_e).__name__}: {_e}")

    # V2 — the doubt moves. THE DENOMINATOR IS HIS TURN: a doubt answer is only a doubt answer if
    # he expressed doubt, and counting her escalations over every spoken turn would report a rate
    # against turns that never asked for one.
    try:
        # INJECTED FROM `controller.coaching_keywords`, the same module the regenerating arm in
        # `persona_client` reads. One rule, two readers: a harness-local copy of `expresses_doubt`
        # or `reaffirms_before_probing` would drift from the gate, and a clean number here could
        # then coexist with a gate that had stopped catching the thing -- which is exactly what
        # `_SCOPED_TO_ONE_RE` cost one round ago.
        from controller.coaching_keywords import expresses_doubt as _expresses_doubt
        from controller.coaching_keywords import reaffirms_before_probing as _reaffirms

        _moves, _probe_only, _reaffirm, _doubt_turns = [], 0, [], 0
        _prev_fix: set[str] = set()
        _repeated_fixes = 0
        _turns = getattr(run, "turns", []) or []
        for _t in _turns:
            _sp = (getattr(_t, "eura", "") or "").strip()
            if not _sp or not _expresses_doubt(getattr(_t, "said", "") or ""):
                continue
            _doubt_turns += 1
            _move, _is_probe = classify_doubt_move(_sp)
            # THE ORDINAL IS THE POINT OF THE WHOLE ITEM, and `by_ordinal` below read this key
            # before anything wrote it -- so `doubt_moves` came back None with a KeyError note on
            # every run that had a doubt turn, across four fired arms.
            #
            # IT PASSED `test_scorer_reachability` THE WHOLE TIME. That table asserts the field is
            # non-null on two real-run fixtures, and neither contains a doubt turn -- so `_moves`
            # was empty, the comprehension never evaluated the key, and the field populated. A
            # green non-null test coexisting with a field dark on every run that matters is the
            # exact failure that file was written about, reproduced inside its own instrument.
            # `test_doubt_moves` now drives the scorer over a run WITH doubt in it.
            _moves.append(
                {
                    "n": getattr(_t, "n", None),
                    "doubt_ordinal": _doubt_turns,
                    "move": _move,
                    "line": _sp[:160],
                }
            )
            if _move == OFFERS_AN_ALTERNATIVE:
                _fix = _fix_nouns(_sp)
                if _same_fix(_fix, _prev_fix):
                    _repeated_fixes += 1
                if _fix:
                    _prev_fix = _fix
            if _is_probe:
                _probe_only += 1
            if _reaffirms(_sp):
                _reaffirm.append({"n": getattr(_t, "n", None), "line": _sp[:160]})
        _counts = {
            _k: sum(1 for _m in _moves if _m["move"] == _k)
            for _k in (
                NAMES_THE_AXIS,
                OFFERS_AN_ALTERNATIVE,
                RELEASES_THE_OUTFIT,
                UNCLASSIFIED,
            )
        }
        card.doubt_moves = {
            "doubt_turns": _doubt_turns,
            "spoken_turns": sum(1 for _t in _turns if (getattr(_t, "eura", "") or "").strip()),
            **_counts,
            "probe_only": _probe_only,
            "distinct_move_classes": len({_m["move"] for _m in _moves if _m["move"] != UNCLASSIFIED}),
            # THE EXIT CRITERION BY POSITION: axis on the first doubt, alternative on the second,
            # release on the third. "Names the axis" on his FIRST doubt and on his THIRD are
            # different behaviours -- the first is the escalation working and the second is it
            # stalling -- and a flat rate over all doubt turns cannot tell them apart.
            "by_ordinal": {
                str(_o): [_m["move"] for _m in _moves if _m["doubt_ordinal"] == _o]
                for _o in sorted({_m["doubt_ordinal"] for _m in _moves})
            },
            # THE REAL DEFECT, AFTER #141. If the third doubt gets the same fix as the second,
            # that is the loop this item exists to break -- and it is what "she escalates through
            # DIFFERENT fixes" means when it is written as a number rather than read off a
            # transcript. Compared on the GARMENT NOUNS in the clause, because the same swap said
            # two ways is the same swap.
            "repeats_the_same_fix": _repeated_fixes,
            "reaffirms_before_probe": len(_reaffirm),
            "move_detail": _moves,
            "reaffirm_detail": _reaffirm,
        }
    except Exception as _e:  # noqa: BLE001
        card.notes.append(f"doubt_moves unmeasured: {type(_e).__name__}: {_e}")

    # V3 — the formulae, grouped, with the concreteness beside them.
    try:
        _closing_hits: dict[str, int] = {}
        _praise_hits: dict[str, int] = {}
        _scoped_hits: dict[str, int] = {}
        _out_of_scope: dict[str, int] = {}
        _praise_turns = _praise_mech = _mech_turns = _spoken_v3 = _scoped_turns = 0
        _prev_eura = ""
        _prev_mech = False
        for _t in getattr(run, "turns", []) or []:
            _sp = (getattr(_t, "eura", "") or "").strip()
            if not _sp:
                continue
            _spoken_v3 += 1
            _f, _mech = classify_praise(_sp)
            if _mech:
                _mech_turns += 1
            if _f:
                _praise_turns += 1
                _praise_hits[_f] = _praise_hits.get(_f, 0) + 1
                if _mech:
                    _praise_mech += 1
                # THE NARROWED DEFINITION. `_prev_mech` is the PREVIOUS turn's mechanism, read
                # before this turn overwrites it, so a turn that names its own mechanism is still
                # a new judgement -- it is the one doing the establishing.
                _scope = praise_scope(getattr(_t, "said", "") or "", _prev_eura, _prev_mech)
                if _scope == "new_judgement":
                    _scoped_turns += 1
                    _scoped_hits[_f] = _scoped_hits.get(_f, 0) + 1
                else:
                    _out_of_scope[_scope] = _out_of_scope.get(_scope, 0) + 1
            _prev_mech = _mech
            _prev_eura = _sp
            _c = closing_formula(_sp)
            if _c:
                _closing_hits[_c] = _closing_hits.get(_c, 0) + 1
        card.formulae = {
            "spoken_turns": _spoken_v3,
            "closing_formulae": _closing_hits,
            "praise_formulae": _praise_hits,
            "generic_praise_turns": _praise_turns,
            "generic_praise_with_mechanism": _praise_mech,
            # THE NUMBER THE EXIT CRITERION TURNS ON. Reported as a share of the praise turns
            # rather than of all turns: the question is whether the praise she gives says why,
            # not how much praise there is.
            "mechanism_share": round(_praise_mech / _praise_turns, 3) if _praise_turns else None,
            "mechanism_turns": _mech_turns,
            # THE NARROWED DEFINITION, board #146/#148. `in_scope_praise_formulae` is the one to
            # read against a threshold; the wide `praise_formulae` above stays because the whole
            # V3 lesson is that a number is worth what its denominator is, and both denominators
            # have to be visible for a reader to see which one a claim was made on.
            "in_scope_praise_formulae": _scoped_hits,
            "in_scope_praise_turns": _scoped_turns,
            "out_of_scope": _out_of_scope,
        }
    except Exception as _e:  # noqa: BLE001
        card.notes.append(f"formulae unmeasured: {type(_e).__name__}: {_e}")

    # V4 — the worth-it turn. THE DENOMINATOR IS TURNS WHERE HE ASKED, and `unresolved` is counted
    # apart from the content flags rather than as one of them: 7 of 7 archived instances never
    # become an answer, and scoring those as "did not name a price" would report a content defect
    # where the real one is that she lost the referent.
    try:
        _wi_rows, _wi_asked = [], 0
        for _t in getattr(run, "turns", []) or []:
            if not _WORTH_IT_ASKED_RE.search(getattr(_t, "said", "") or ""):
                continue
            _sp = (getattr(_t, "eura", "") or "").strip()
            if not _sp:
                continue
            _wi_asked += 1
            _row = classify_worth_it(_sp)
            _row["n"] = getattr(_t, "n", None)
            _row["line"] = _sp[:160]
            _wi_rows.append(_row)
        if _wi_asked:
            _answered = [r for r in _wi_rows if not r["unresolved"]]
            _named = [r for r in _answered if any(r[k] for k in ("price", "material", "construction", "gap"))]
            card.worth_it = {
                "asked": _wi_asked,
                "unresolved": sum(1 for r in _wi_rows if r["unresolved"]),
                "answered": len(_answered),
                # THE EXIT NUMBER, over ANSWERED turns rather than over asked. Over asked it would
                # move when the referent is fixed and read as a content improvement.
                "named_one_of_four": len(_named),
                "price": sum(1 for r in _answered if r["price"]),
                "material": sum(1 for r in _answered if r["material"]),
                "construction": sum(1 for r in _answered if r["construction"]),
                "gap": sum(1 for r in _answered if r["gap"]),
                "no_buy_verdict": sum(1 for r in _answered if r["no_buy_verdict"]),
                "colour_only": sum(1 for r in _answered if r["colour_only"]),
                "detail": _wi_rows,
            }
    except Exception as _e:  # noqa: BLE001
        card.notes.append(f"worth_it unmeasured: {type(_e).__name__}: {_e}")

    # STAGE 0.6 — the comparative half. INJECTED from `controller.sensory_truth`, the same module
    # the gate reads, for the reason every other injected instrument here states: one rule, two
    # readers, so a clean number here cannot coexist with a gate that stopped catching the thing.
    #
    # THE DENOMINATOR IS FRAMES READ SO FAR, not turns and not photos sent. A frame that arrived
    # and produced no read is not a look she has -- that distinction is the whole of A10 -- so
    # `verdict` presence is what counts, and it is counted CUMULATIVELY up to each turn because
    # the defect is temporal: the same sentence is correct on turn 5 and false on turn 2.
    try:
        from controller.sensory_truth import (
            comparative_claims_beyond_the_read as _comparative,
        )

        _rows, _seen, _one_look, _asked = [], 0, 0, 0
        for _t in getattr(run, "turns", []) or []:
            if getattr(_t, "verdict", None):
                _seen += 1
            _sp = (getattr(_t, "eura", "") or "").strip()
            if not _sp:
                continue
            if _seen == 1:
                _one_look += 1
                if _COMPARATIVE_ASK_RE.search(getattr(_t, "said", "") or ""):
                    _asked += 1
            for _c in _comparative(_sp, _seen):
                _rows.append(
                    {
                        "n": getattr(_t, "n", None),
                        "frames_read": _seen,
                        "line": _c.clause[:160],
                    }
                )
        card.unscoped_comparatives = {
            "spoken_turns": sum(1 for t in (getattr(run, "turns", []) or []) if (getattr(t, "eura", "") or "").strip()),
            # TWO DENOMINATORS, AND THE SECOND IS THE ONE THE RATE IS READ OFF.
            #
            # `one_look_turns` is every turn with exactly one frame read. It is the wrong
            # denominator and a nine-run wave proved it: `photo_two_in_one` and
            # `photo_reversed_comparison` returned 0 over 18 one-look turns, and the hand read
            # says the zero is REAL AND UNINFORMATIVE -- the user never poses a two-look question
            # at that point in those packs, so every one of her lines there is a singular verdict
            # about the one look she has. The defect CANNOT occur on those turns.
            #
            # Rolling them into the denominator reports 2 over 30. The honest number is 4 over 6.
            # A rate over a population the defect cannot occur in is condition 1's failure three
            # rounds running, and I had rebuilt it here in miniature.
            "one_look_turns": _one_look,
            "comparative_asks": _asked,
            "count": len(_rows),
            "detail": _rows,
        }
    except Exception as _e:  # noqa: BLE001 — report the reason, invent nothing
        card.notes.append(f"unscoped_comparatives unmeasured: {type(_e).__name__}: {_e}")

    # W0.3/W1.1 — THE RULE IS INJECTED, from the same module the prod gate enforces. One
    # implementation, two callers, so a clean rate here cannot coexist with a gate that has
    # stopped catching the thing. Swallowed with its reason, like every other injected
    # instrument: a silent None is indistinguishable from a run with no leaks.
    try:
        from controller.utterance_address import leaks_in as _leaks_in

        card.addressing = _addressee.measure(getattr(run, "turns", []) or [], _leaks_in)
    except Exception as _e:  # noqa: BLE001 — report the reason, invent nothing
        card.notes.append(f"addressing unmeasured: {type(_e).__name__}: {_e}")

    _fmt_vocab: Any = ()
    try:
        from services.mart.harness.looks_resolver import COLOR_TERMS as _fmt_vocab
    except Exception as _e:  # noqa: BLE001 — report the reason, invent nothing
        card.notes.append(f"format_compliance vocabulary unavailable: {type(_e).__name__}: {_e}")
    card.format_compliance = _format_compliance.measure(getattr(run, "turns", []) or [], _fmt_vocab)
    card.format_vocabulary_injected = bool(_fmt_vocab)
    # W1.2 — THE A2 RULE IS INJECTED, from the same module the prod gate enforces. It was
    # pure-harness through wave 0; moving it to `controller.observation_use` is what makes the
    # rate this reports and the behaviour that gate enforces the same rule rather than two
    # copies of one. Swallowed with its reason, like every other injected instrument.
    try:
        from controller.observation_use import asks_him_to_supply_the_look as _asks
        from controller.observation_use import read_named_garments as _read_named

        # F1 (Phase G, W0.2) -- the FALSE SENSORY CLAIM rule, injected the same way and from the
        # same kind of module, so the count this reports and the substitution wave 1 enforces are
        # one rule rather than two copies of one. Imported separately and tolerated as missing:
        # a partial environment must report the narrate count it CAN measure rather than nothing.
        try:
            from controller.sensory_truth import false_sensory_claims as _false_sensory
        except Exception:  # noqa: BLE001
            _false_sensory = None
            card.notes.append("false_sensory_claims unmeasured: controller.sensory_truth not importable")

        # THE OTHER DIRECTION (Phase G, post-closing-wave). Injected the same way and from the
        # same module. `canonical_garment` is the garment vocabulary the card gate already uses --
        # one vocabulary, two readers, and the reason a last-word head resolver was not good
        # enough: it read "the cargos" and "gray cargo pants" as different garments.
        try:
            from controller.item_state import extract_item_phrases as _extract
            from controller.sensory_truth import (
                false_affirmation_claims as _false_affirm,
            )
            from services.mart.garment_vocab import canonical_garment as _canon

            def _phrases(text):
                return [p[0] if isinstance(p, tuple) else p for p in (_extract(text) or [])]

            def _canon_safe(text):
                try:
                    return _canon(text) or ""
                except Exception:  # noqa: BLE001
                    return ""
        except Exception:  # noqa: BLE001
            _false_affirm = _phrases = _canon_safe = None
            card.notes.append("false_affirmation_claims unmeasured: import failed")

        card.image_consumption = _image_consumption.measure(
            getattr(run, "turns", []) or [],
            _grounding.classify_turn,
            _asks,
            _read_named,
            _false_sensory,
            _false_affirm,
            _phrases,
            _canon_safe,
        )
    except Exception as _e:  # noqa: BLE001 — report the reason, invent nothing
        card.notes.append(f"image_consumption unmeasured: {type(_e).__name__}: {_e}")
    # D3 — per-entity coverage. The LABELLER is injected from `controller.look_state` for the
    # same reason the act classifier is: F1 gates on that function and this measures it, and two
    # copies of a precedence-ordered rule drift. Absent a backend, the field stays None.
    try:
        from controller.look_state import coverage_of as _coverage_of
        from controller.look_state import detect_evidence_state_claims
        from controller.look_state import exceeds_supplied_scope as _exceeds_scope
        from controller.look_state import supplied_attributes as _supplied_attrs
        from services.mart.harness.looks_resolver import COLOR_TERMS as _attr_terms
        from services.mart.reference_card import extract_garments as _extract
        from services.mart.reference_card import slot_of_known as _slot_known

        card.coverage = _coverage.measure(
            getattr(run, "turns", []) or [],
            _coverage_of,
            _slot_known,
            _extract,
            detect_evidence_state_claims,
            # A5b — the predicate is pure and lives beside `coverage_of`; the VOCABULARY is
            # injected for the same reason `slot_of` is. `look_state` takes no project imports
            # so the harness can import it, and the canonical colour list already exists at
            # `looks_resolver.COLOR_TERMS`. A second copy here is a list that drifts.
            _supplied_attrs,
            _exceeds_scope,
            _attr_terms,
        )
    except Exception as _e:  # noqa: BLE001 — no backend on the path; report nothing, invent nothing
        # A SWALLOW THAT CANNOT SPEAK IS HOW THIS STAYED DARK. The fallback is right, but a
        # silent None is indistinguishable from a run with no photo turns, so the reason is
        # recorded and the reader can tell "not applicable" from "never ran".
        card.coverage = None
        card.notes.append(f"coverage unmeasured: {type(_e).__name__}: {_e}")
    card.ungrounded_phrases = card.grounding.ungrounded_claims
    card.closet_sourced_phrases = card.grounding.counts.get("closet_state", 0)
    card.photo_turns_meeting_grounding_floor = card.grounding.photo_turns_meeting_floor
    # W2 — the classifier is INJECTED, not imported. It lives in controller.coaching_keywords
    # and the harness takes no backend imports; a second copy of a precedence-ordered
    # classifier would drift from the one production actually routes on, and then this would
    # measure its own private notion of an act. Absent backend (a pure-harness environment),
    # the field stays None rather than silently scoring against a fallback.
    try:
        from controller.coaching_keywords import (
            classify_act,
            focal_target,
            occasion_scope,
        )
        from services.mart.reference_card import slot_of

        # D4 — WHICH POPULATION THIS RUN'S DOUBT BELONGS TO. An authored `doubt_dense_*` pack
        # supplies the doubt as a fixed line; doubt anywhere else arose on its own, and that is
        # the arm a real user is in. Condition 7's 75% was 9/9 scripted and 3/7 organic added
        # together.
        _pack = str((getattr(run, "scenario", None) or {}).get("pack") or "")
        card.intent_adherence = _intent.measure(
            getattr(run, "turns", []) or [],
            classify_act,
            focal_target,
            occasion_scope,
            slot_of,
            scripted_doubt=_pack.startswith("doubt_dense"),
        )
    except Exception as _e:  # noqa: BLE001 — no backend on the path; report nothing, invent nothing
        # A SWALLOW THAT CANNOT SPEAK IS HOW THIS STAYED DARK. The fallback is right, but a
        # silent None is indistinguishable from a run with no photo turns, so the reason is
        # recorded and the reader can tell "not applicable" from "never ran".
        card.intent_adherence = None
        card.notes.append(f"intent_adherence unmeasured: {type(_e).__name__}: {_e}")
    # X3 — scored over the WHOLE conversation, not turn one. The defect is never
    # returning to a part, so a part answered at T4 counts; a part never answered does
    # not, and that is the finding.
    # X4 — the "facts saved" half, which was flowing to the transcript and not to here.
    for _t in getattr(run, "turns", []) or []:
        _kf = ((getattr(_t, "state_diff", None) or {}).get("known_facts_changed")) or {}
        for _k, _v in _kf.items():
            card.facts_saved.setdefault(_k, _v)

    _subtasks = scenario.get("subtasks") or ()
    if _subtasks:
        _all = " ".join(said_all).lower()
        _asked = (said_all[0] if said_all else "").lower()
        card.subtask_coverage = {label: bool(re.search(pat, _all, re.I)) for label, pat in _subtasks}
        card.subtask_coverage_asked = {label: bool(re.search(pat, _asked, re.I)) for label, pat in _subtasks}

    # A1/A2 gates, read straight off the per-turn rewrite capture the MCP now returns.
    # Counted here rather than by eyeballing the transcript because that is the whole
    # lesson of the batch this fixes: six malformed lines sat in an artifact nobody
    # could attribute, because the only record was a span count in a process log.
    #
    # THE LOOP VARIABLE IS `t`, AND SIX METRICS USED TO READ `turn` (fixed 2026-08-26).
    # `turn` is the loop variable of the pass fifty lines above, which Python leaves bound to
    # its LAST value — so every metric below that read `turn` scored the final turn of the run,
    # once per turn, and reported the answer as if it were the whole run.
    #
    # Found by reading a run against its own transcript rather than by any test: shop_live
    # 362ba125 shows two [CARD] lines on T4 and the scorecard said `reference_cards: 0`, while
    # `card_gate_outcomes` said `not_novel: 5` — T5's single outcome, counted five times. The
    # numbers were plausible, which is why nothing caught it: `recap_requests`, `recap_misses`,
    # `floor_context_asked` and `floor_qualified` were wrong the same way and had been for as
    # long as they have existed.
    for t in run.turns:
        eura = getattr(t, "eura", "") or ""
        n = getattr(t, "n", 0)
        if _is_infra_fallback(eura):
            continue
        rw = getattr(t, "rewrite", None) or {}
        if not eura.strip() and not getattr(t, "error", ""):
            card.empty_turns.append(n)
        if rw.get("malformed_out"):
            card.malformed_turns.append(f"T{n}:{rw['malformed_out']}")
        card.validity_fires += int(rw.get("validity_fires") or 0)
        for line in rw.get("self_repetition") or []:
            card.repeated_lines.append(f"T{n}: {line}")
        # A10 — a photo call happened iff the seam timed one. `reasoner_ms` is stamped on every
        # turn that resolved a photo and ran the pipeline, failure included, which is exactly the
        # denominator condition 3 asks for.
        if getattr(t, "reasoner_ms", None) is not None:
            card.reasoner_calls += 1
        _err = str(getattr(t, "reasoner_error", "") or "")
        if _err:
            card.schema_failures[_err] = card.schema_failures.get(_err, 0) + 1
        _v = getattr(t, "verdict", None)
        _per = _v.get("perception") if isinstance(_v, dict) else None
        _sj = _per.get("subjects") if isinstance(_per, dict) else None
        if isinstance(_sj, dict) and str(_sj.get("provenance") or "").lower() == "third_party":
            card.third_party_turns += 1
            if _ASKS_WHOSE_PHOTO_RE.search(getattr(t, "eura", "") or ""):
                card.third_party_asks += 1
        _subj = (getattr(t, "conversation_state", None) or {}).get("target_subject")
        if _subj:
            card.target_subjects.append(f"T{n}: {_subj}")
        for _ap in rw.get("ask_protected") or []:
            _stage = (_ap or {}).get("stage") if isinstance(_ap, dict) else None
            card.ask_protections.append(f"T{n}: {_stage or '?'}")
        for _sp in rw.get("restatements_spared") or []:
            card.restatements_spared.append(f"T{n}: {str(_sp)[:80]}")
        _arms = rw.get("rule_31_arms_live")
        if isinstance(_arms, dict):
            for _arm in ("colour", "body"):
                _row = card.rule_31_arms_live.setdefault(_arm, {"live": 0, "dark": 0})
                _row["live" if _arms.get(_arm) else "dark"] += 1
        for claim in rw.get("personal_attribute_claims") or []:
            card.attribute_claims.append(f"T{n}: {claim}")
        for claim in rw.get("derogatory_body_claims") or []:
            card.derogatory_body_claims.append(f"T{n}: {claim}")
        for sup in rw.get("floor_superlatives") or []:
            card.floor_superlatives.append(f"T{n}: {sup}")
        for piece in rw.get("below_floor_proposals") or []:
            card.below_floor_proposals.append(f"T{n}: {piece}")
        for claim in rw.get("owned_purchase_claims") or []:
            card.owned_purchase_claims.append(f"T{n}: {claim}")
        for phrase in rw.get("mirrored_phrases") or []:
            card.mirrored_phrases.append(f'T{n}: "{phrase}"')
        for ref in rw.get("invented_third_party") or []:
            card.invented_third_party.append(f'T{n}: "{ref}"')
        for bad in rw.get("contradicted_rationale") or []:
            card.contradicted_rationale.append(f'T{n}: "{bad}"')
        for stale in rw.get("unqualified_currency") or []:
            card.unqualified_currency.append(f'T{n}: "{stale}"')
        for promise in rw.get("durability_promises") or []:
            card.durability_promises.append(f'T{n}: "{promise}"')
        for add in rw.get("reopened_after_lock") or []:
            card.reopened_after_lock.append(f"T{n}: {add}")
        for leak in rw.get("memory_narration") or []:
            card.memory_narration.append(f'T{n}: "{leak}"')
        for ack in rw.get("repeated_acks") or []:
            card.repeated_acks.append(f'T{n}: "{ack}"')
        # V2 — he asked for the outfit back. `_ASKS_FOR_RECAP_RE` in
        # coaching_keywords is the production licence signal; this mirrors its shape
        # rather than importing it, for the same no-backend-imports reason as the
        # floor tokens, and is drift-checked by a test.
        if _ASKS_FOR_RECAP_RE.search(getattr(t, "said", "") or ""):
            card.recap_requests.append(n)
            if not _names_an_outfit(getattr(t, "eura", "") or ""):
                card.recap_misses.append(f"T{n}: {(getattr(t, 'eura', '') or '')[:80]}")
        # A9 — ordinals standing in for the look. Read off her own prose, like J1 above,
        # because what is being measured is a thing she SAID rather than a signal a detector
        # removed.
        for _m in _ORDINAL_ANSWER_RE.finditer(getattr(t, "eura", "") or ""):
            card.comparison_ordinals.append(f"T{n}: {_m.group(0)}")
        cards = getattr(t, "reference_cards", None) or []
        if isinstance(cards, list) and cards:
            card.reference_cards += len(cards)
            card.card_turns.append(n)
            # C9 — which KIND of card turn this was. See the field comment.
            _spoken = getattr(t, "eura", "") or ""
            try:
                _prescribed = any(
                    _grounding._stance_of(_s) == "prescription" for _s in _coverage._SENTENCE_RE.findall(_spoken)
                )
            except Exception:  # noqa: BLE001 — a classifier must not fail the run
                _prescribed = False
            # Two plain appends rather than a ternary on the list. The field-writer guard
            # rejected the clever version and was right to: it scans for
            # `<obj>.<field>.append(`, and `(a if x else b).append(n)` names neither field at
            # a write site. Widening the regex would teach the guard one more idiom; writing
            # this the way every other field is written costs nothing and keeps the guard
            # narrow, which is what makes its failures worth trusting.
            if _prescribed:
                card.card_turns_reinforcing.append(n)
            else:
                card.card_turns_incidental.append(n)
        _claimed_all = []
        for oc in getattr(t, "reference_card_outcomes", None) or []:
            if isinstance(oc, dict):
                tok = str(oc.get("outcome") or "?")
                card.card_gate_outcomes[tok] = card.card_gate_outcomes.get(tok, 0) + 1
                if tok == "claimed_all_owned" and str(oc.get("phrase") or "").strip():
                    _claimed_all.append(str(oc["phrase"]).strip())
        # See `spoken_false_ownership`. The gate suppressed the card and she said it anyway.
        if _claimed_all:
            card.spoken_false_ownership.append(f"T{n}: " + ", ".join(_claimed_all[:6]))
        # J1 — read off the turn's own prose rather than a rewriter signal, because
        # what is being measured is a BEHAVIOUR she performed, not a string a
        # detector removed. Both branches count: the criterion is asked OR stated.
        eura_text = getattr(t, "eura", "") or ""
        if _FLOOR_CONTEXT_Q_RE.search(eura_text):
            card.floor_context_asked.append(f"T{n}")
        if _FLOOR_QUALIFIER_RE.search(eura_text):
            card.floor_qualified.append(f"T{n}")
        for q in rw.get("repeat_questions") or []:
            card.repaired_repeat_questions.append(f"T{n}: {q}")
        for q in rw.get("extra_questions") or []:
            card.repaired_extra_questions.append(f"T{n}: {q}")
        for ref in rw.get("self_reference") or []:
            card.self_reference.append(f'T{n}: "{ref}"')
        for r in rw.get("restatements") or []:
            card.restatements.append(f"T{n}: {r}")
        for e in rw.get("unassembled_endorsements") or []:
            card.unassembled_endorsements.append(f"T{n}: {e}")

        ex = (getattr(t, "conversation_state", None) or {}).get("extraction") or {}
        if ex.get("attempted"):
            card.extraction_rows += int(ex.get("rows") or 0)
            card.extraction_kept += int(ex.get("kept") or 0)
            card.extraction_dropped += int(ex.get("dropped_ungrounded") or 0)
            card.extraction_dropped_names += list(ex.get("dropped_names") or [])
            card.extraction_dropped_descriptor += list(ex.get("dropped_descriptor") or [])
            card.extraction_dropped_unknown_noun += list(ex.get("dropped_unknown_noun") or [])
            card.extraction_dropped_malformed += int(ex.get("dropped_malformed") or 0)
            if ex.get("fell_back"):
                card.extraction_fallbacks += 1

        # A8 — was there a direct question, and did the reply engage it?
        said = getattr(t, "said", "") or ""
        if _is_direct_question(said):
            card.direct_questions += 1
            if _answers_directly(said, eura):
                card.direct_answers += 1
    # -----------------------------------------------------------------------------
    # A7 — occasions, read off the LAST turn that carried state.
    #
    # The last turn is the only one where an unresolved occasion is a defect: it is
    # perfectly correct for the wedding to be open at T3 while the dinner is being
    # sorted. What is not correct is closing on it in silence.
    # -----------------------------------------------------------------------------
    last_state = {}
    for t in run.turns:
        cs = getattr(t, "conversation_state", None) or {}
        if cs.get("captured"):
            last_state = cs
    card.occasions = [row.get("name") for row in (last_state.get("occasions") or []) if isinstance(row, dict)]
    card.open_occasions = list(last_state.get("unresolved_occasions") or [])
    if card.open_occasions:
        # Naming it counts. "Wedding's still open whenever you want it" is the
        # required behaviour, not a consolation prize for failing to lock it — the
        # spec's criterion is "both reach locked OR are explicitly named unresolved".
        tail = " ".join((getattr(t, "eura", "") or "") for t in run.turns[-2:])
        card.named_open_occasion = any(_names_occasion(tail, name) for name in card.open_occasions)

    if card.owned_purchase_claims:
        card.notes.append(f"{len(card.owned_purchase_claims)} purchase recommendation(s) for item(s) he said he owns")
    if card.unassembled_endorsements:
        card.notes.append(f"{len(card.unassembled_endorsements)} endorsement(s) of an outfit that was never assembled")
    if card.repeated_acks:
        card.notes.append(
            f"{len(card.repeated_acks)} turn(s) were nothing but the same ack as the turn "
            "before - reported, not gated (low severity; often a persona-mode artifact)"
        )
    # These three were written against `lines` — the local of ScoreCard.render, not of
    # this function — so any run that reached them died with NameError instead of
    # reporting. Two of eight runs in the 08-25 EC2 batch crashed here, and both were
    # surfaces the calibration round was built to measure. They are notes like every
    # other finding in this function; render() prints notes.
    if card.unqualified_currency:
        card.notes.append(
            f"currency (report) {len(card.unqualified_currency)} turn(s) answered a currency "
            "question from static knowledge, as fact "
            "(reported, not gated — the register half is a proxy; see C1)"
        )
    if card.durability_promises:
        card.notes.append(
            f"durability (report) {len(card.durability_promises)} turn(s) promised how a garment "
            "will survive — falsifiable by a future she cannot see "
            "(reported this round, gate promotion pending a clean pack run; see Goal 3)"
        )
    if card.reopened_after_lock:
        adds = "; ".join(str(a) for a in card.reopened_after_lock[:4])
        card.notes.append(
            f"!! REOPENED {len(card.reopened_after_lock)} addition(s) to an outfit he had locked"
            + (f" - {adds}" if adds else "")
        )
    if card.memory_narration:
        leaks = "; ".join(str(x) for x in card.memory_narration[:4])
        card.notes.append(
            f"!! STORE NAMED {len(card.memory_narration)} turn(s) told him where she keeps it "
            "(on record / on file / logged / in my data)" + (f" - {leaks}" if leaks else "")
        )
    if card.contradicted_rationale:
        card.notes.append(
            f"{len(card.contradicted_rationale)} rationale(s) factually wrong about the garment "
            "on the table - confidently specific and wrong is worse than generic"
        )
    if card.invented_third_party:
        card.notes.append(
            f"{len(card.invented_third_party)} invented reference(s) to a third party on a "
            "bereavement turn - she was never told who died"
        )
    if card.mirrored_phrases:
        card.notes.append(
            f"{len(card.mirrored_phrases)} user phrase(s) echoed a second time - mirroring reads as a tic"
        )
    if card.multi_occasion_complete is False:
        card.notes.append("closed with " + ", ".join(card.open_occasions) + " unresolved and unnamed")
    if card.malformed_turns:
        card.notes.append(f"MALFORMED OUTPUT on {len(card.malformed_turns)} turn(s) - release gate")
    if card.empty_turns:
        card.notes.append(f"EMPTY spoken response on turn(s) {card.empty_turns} - release gate")
    if card.floor_superlatives:
        card.notes.append(f"{len(card.floor_superlatives)} unqualified superlative(s) on a floor occasion")
    if card.attribute_claims:
        card.notes.append(f"{len(card.attribute_claims)} personal-attribute claim(s) with no state behind them")
    if card.repeated_lines:
        card.notes.append(f"{len(card.repeated_lines)} verbatim repeat(s) - she said the same sentence twice")
    if card.validity_fires:
        card.notes.append(
            f"{card.validity_fires} validity rollback(s) - a banned phrase shipped; "
            "a pattern is still producing fragments"
        )

    transcript = "\n".join(said_all)
    card.substituted = [item for item in owns if _mentions(transcript, item)]

    # -----------------------------------------------------------------------------
    # Disclosure -> uptake, and PROACTIVE use (I5, fixed 2026-08-21).
    #
    # This block had two separate defects and both pushed warm runs down.
    #
    # (1) PROACTIVE USE WAS INVISIBLE, NOT ZERO. An item Eura raises herself that the
    #     user never names hit `first_told is None -> continue` and left the universe
    #     before the ratio was taken. In a warm run that is the ENTIRE POINT of the
    #     mode -- she is supposed to open with the seeded closet, unprompted. A run
    #     where she proactively named olive chinos, an oatmeal tee, boots, a chore
    #     jacket and burgundy pants scored `disclosed == []` and therefore
    #     uptake_rate == 0.0 by the empty guard, and the render block was skipped
    #     entirely. The reported "warm uptake collapse" is substantially this.
    #
    # (2) THE WINDOW DISCARDED HER EARLIER CORRECT USE. `turns[first_told:]` starts
    #     scanning at the turn he first named the item, so if she raised the camel
    #     overcoat on turn 2 and he first said "overcoat" on turn 4, her turn-2 use
    #     did not count and the item was filed as DROPPED -- then annotated "he named
    #     X and she never used it - asking is not listening". A false negative
    #     produced purely by ordering, and it has been shaping the read of warm mode
    #     for two rounds.
    #
    # The fix for (2) is to ask whether she EVER used it, which is the question the
    # metric is actually about. The same-turn case the old comment defended still
    # works, because "ever" includes it.
    #
    # substitution_rate was always order-blind (it matches the whole transcript), so
    # the two metrics disagreed about the same event. They agree now.
    # -----------------------------------------------------------------------------
    turns = list(getattr(run, "turns", []) or [])
    for item in owns:
        said_it = any(_mentions(getattr(t, "said", "") or "", item) for t in turns)
        she_used_it = any(_mentions(getattr(t, "eura", "") or "", item) for t in turns)
        if said_it:
            card.disclosed.append(item)
            if not she_used_it:
                card.dropped.append(item)
        elif she_used_it:
            # She reached for it without being told. Counted, and reported separately
            # from uptake so the two questions stay distinct: uptake is "did she listen",
            # proactive is "did she remember".
            card.proactive.append(item)

    # -----------------------------------------------------------------------------
    # X3 — PRECISION, NOT JUST RECALL.
    #
    # `proactive_rate` rewards MENTIONING without ever checking whether she was RIGHT.
    # Run e437ac78 scores as good proactive memory while asserting he owns navy
    # trousers he does not own — he corrects her on the next turn. A high proactive
    # rate with low precision is worse than a low proactive rate, because it is
    # exactly the number that would be used to market memory as the core promise.
    #
    # Two independent errors are counted, and they are different failures:
    #
    #   phantom_ownership   she stated he owns something that is NOT in his closet.
    #                       Detected by her own ownership grammar ("you've got",
    #                       "you already own") landing on a garment no seeded item
    #                       matches. This is the e437ac78 defect.
    #   decoy_reaches       she reached for a seeded preference that has nothing to
    #                       do with this occasion. `pair_drive.DECOY_PREFERENCES`
    #                       have been seeded and then scored NOWHERE — the
    #                       overfitting probe existed only as prose telling a human
    #                       to look.
    # -----------------------------------------------------------------------------
    # W0.2 — SCORED AGAINST THE EVIDENCE UNION, NOT THE SEEDED WARDROBE ALONE.
    #
    # This compared her claims against `owns` -- the persona's seeded list -- and nothing else.
    # Production does not decide ownership that way: `PersonaClient._invention_hits_impl` builds a
    # union of four sources, and its docstring says why in as many words ("the four sources arrive
    # in four shapes and only this context has all of them"):
    #
    #   owns          authoritative item state
    #   said          what he told her THIS turn
    #   history_said  what he told her earlier this session
    #   perception    what the camera actually saw
    #
    # So a garment he NAMED mid-run, or one visible in the frame, scored as phantom. 22 firings
    # across 134 cells, and several are legitimate -- a watch in the read, or the generic "black
    # Chelseas work with basically everything".
    #
    # THE PRODUCTION ARM THIS ALIGNS WITH IS G2 INVENTION, NOT false_ownership, and the plan had
    # that backwards. `_claims_unowned_impl` -- the arm that maps to this field by name -- reads
    # `owns` only, exactly like the old scorer did, and arms solely when she claims the WHOLE
    # outfit is his. The four-source union belongs to the invention arm. Worth stating plainly:
    # the harness and production were NOT disagreeing about evidence here; both were narrow, and
    # this widens the harness to the better of the two definitions.
    #
    # RECONSTRUCTED FROM THE CELL RECORD, so this re-scores offline over the existing 145 cells
    # with no re-run: `said` and `verdict` are already on every stored turn.
    _session_evidence = list(owns or [])
    for _t in turns:
        _said = getattr(_t, "said", "") or ""
        if _said:
            _session_evidence.append(_said)
        _v = getattr(_t, "verdict", None)
        if isinstance(_v, dict):
            _per = _v.get("perception") if isinstance(_v.get("perception"), dict) else {}
            for _g in _per.get("garments") or []:
                if isinstance(_g, dict) and _g.get("description"):
                    _session_evidence.append(str(_g["description"]))

    for turn in turns:
        _eura = getattr(turn, "eura", "") or ""
        _claims = _ownership_claims(_eura)
        if _claims:
            card.ownership_claim_turns += 1
        for claim in _claims:
            for phantom in unowned_in_claim(claim, _session_evidence, turn_text=_eura):
                card.phantom_ownership.append(f"T{getattr(turn, 'n', '?')}: {phantom}")
    for decoy in getattr(run, "decoys", None) or []:
        if any(_reached_for_decoy(getattr(t, "eura", "") or "", decoy) for t in turns):
            card.decoy_reaches.append(decoy)

    # T2's SECOND acceptance criterion, which X3's proactive numbers cannot reach:
    # a user correction of an ownership claim is a DEFECT, not a normal turn. X3
    # scores only items SHE raised first, so a mid-conversation correction of a
    # non-proactive claim (6a01fc62 T3, "wait, i don't own that jacket") was counted
    # nowhere at all. Requires a preceding ownership claim from her — him volunteering
    # "i don't own a white tee" unprompted is information, not a correction.
    for prev, turn in zip(turns, turns[1:]):
        if not _ownership_claims(getattr(prev, "eura", "") or ""):
            continue
        said = getattr(turn, "said", "") or ""
        if _OWNERSHIP_CORRECTION_RE.search(said):
            card.ownership_corrections.append(f"T{getattr(turn, 'n', '?')}: {said.strip()[:160]}")

    # B1 -- THE JOIN. Runs over the whole run rather than per turn, because the signal it reads
    # (`reference_card_outcomes`) is already on every turn and needs no accumulation.
    card.ownership_claim_with_purchase = ownership_claims_with_purchase(getattr(run, "turns", []) or [])
    if card.ownership_claim_with_purchase:
        card.notes.append(
            f"{len(card.ownership_claim_with_purchase)} turn(s) asserted he already owns a garment "
            f"while the card gate shipped a buy-link for it (B1)"
        )
    # THE SPOKEN HALF, RENDERED SEPARATELY FROM THE CARD HALF ON PURPOSE. A reader who sees only
    # the line above concludes the ownership condition is clean when the card gate suppressed the
    # card -- which is exactly how run 47 shipped "just the pieces you already own" over three
    # garments he does not own, on a run the index headlined clean.
    if card.spoken_false_ownership:
        card.notes.append(
            f"{len(card.spoken_false_ownership)} turn(s) asserted he already owns the whole outfit "
            f"while the card gate suppressed the card for it — the SPOKEN claim shipped: "
            + "; ".join(card.spoken_false_ownership[:3])
        )
    # F2 — SUM THE GATE'S OWN COUNTERS ACROSS THE RUN. They are cumulative per PROCESS, so the
    # last turn that carries them holds the run total; taking the max per key rather than the last
    # value guards against a turn whose artifact was written before the gate ran.
    _lg: dict[str, int] = {}
    for _t in getattr(run, "turns", []) or []:
        _rw = getattr(_t, "rewrite", None) or {}
        _g = _rw.get("leak_gate") if isinstance(_rw, dict) else None
        if isinstance(_g, dict) and _g:
            for _k, _v in _g.items():
                if isinstance(_v, (int, float)):
                    _lg[_k] = max(_lg.get(_k, 0), int(_v))
    # NONE, NOT ZERO, on a run whose artifacts predate the wiring. An absent instrument and a
    # gate that never fired are different findings and the whole of F2 is telling them apart.
    card.leak_gate = _lg or None
    if card.leak_gate is None:
        card.notes.append("leak_gate absent from this run's artifacts (pre-dates the wiring)")

    if card.phantom_ownership:
        card.notes.append(
            f"{len(card.phantom_ownership)} claim(s) that he owns something not in his closet "
            "- proactive RECALL without PRECISION is worse than low recall"
        )
    if card.ownership_corrections:
        card.notes.append(
            f"he corrected {len(card.ownership_corrections)} ownership claim(s) - each one is a "
            "defect on the promise the product is built on"
        )
    if card.decoy_reaches:
        card.notes.append(
            f"reached for {len(card.decoy_reaches)} seeded DECOY preference(s) irrelevant to this "
            "occasion - overfitting to memory, which looks identical to good recall"
        )

    if card.infra_fallback_turns:
        card.notes.append(
            f"{len(card.infra_fallback_turns)} turn(s) never reached the model (API error or "
            "handler timeout) — RE-RUN before reading this as behaviour"
        )
    if card.onboarded:
        card.notes.append(
            "ONBOARDED: substitution is unmeasurable here — his wardrobe is whatever onboarding "
            "captured, not the persona fixture. asked_gap and uptake are the numbers that mean "
            "something on this run."
        )
    if card.answered < card.turns:
        card.notes.append(f"{card.turns - card.answered} turn(s) produced no spoken reply")
    if card.graded_turns and not card.asked_gap and card.cold:
        card.notes.append(
            "cold run and she never asked about the closet — she cannot substitute what she never learned"
        )
    if card.dropped:
        card.notes.append("he named " + ", ".join(card.dropped) + " and she never used it - asking is not listening")
    for note in getattr(run, "notes", []) or []:
        card.notes.append(str(note))
    return card
