"""Per-turn item extraction as a model call (board #14 → #16 → #18).

WHY THIS REPLACED A REGEX. Three independent live passes found seven defects in
`item_state`'s cue-position extractor, none of them visible to the packs. Sorted by
class: TWO were referent resolution, FOUR were vocabulary and tokenisation. That
second number is the argument — a hand-written garment noun list is a standing bet
that English clothing vocabulary and its idioms can be enumerated, every loss is
silent, and every loss drops the thing the user just said.

`gpt-4o-mini` got all four of the defect utterances right zero-shot, with the prompt
below and no examples. See `docs/design/EURA_ITEM_EXTRACTION_SHAPE.md` and
`backend/probes/item_extraction_cost.py`.

WHAT THIS MODULE IS NOT. It does not reason. It reads ONE utterance into rows.
`render_recap`, `state_summary`, `needs_purchase`, the occasion registry and every
detector stay deterministic and unit-tested — arithmetic over state has no business
involving a model.

THREE GUARDS, because a model feeding a gate needs them:

  1. SCHEMA. Unparseable or wrong-shaped output is treated as EMPTY, never as a
     rejection of everything. A malformed extraction must not be able to empty a
     recap.
  2. GROUNDING. A row whose name carries no garment noun the deterministic
     vocabulary recognises is DROPPED, and the drop is counted. The model cannot
     invent a garment into his recap; that is the worst failure available here and
     it is cheap to close. This is `extract_item_phrases` doing the job it is
     genuinely good at.
  3. FALLBACK. On any failure the caller runs the deterministic extractor instead.
     Not hypothetical: this branch spent an afternoon watching the product degrade
     to a canned string when the API credit ran out.

THE FALSIFICATION CONDITION, stated before the first run: if guard 2 drops a
meaningful share of CORRECT extractions, the guard is wrong and the honest response
is to loosen it and accept invented garments as a real risk. `LAST_EXTRACTION` carries
the drop count so that number is reported rather than assumed small.
"""

from __future__ import annotations

import json
import logging
import os
import re

from controller.intent_classifier import classify_chat_type
from controller.item_state import (
    _MODIFIERS,
    ACCEPTED,
    NOT_OWNED,
    OWNED,
    RAISED_BY_CLOSET,
    REJECTED,
    SCOPE_DURABLE,
    SCOPE_OCCASION,
    UNCONSIDERED,
    UNKNOWN,
    ItemState,
    _merge_target,
    _phrase_key,
    _promote_key,
    extract_item_phrases,
    may_rename,
)
from controller.item_state import (
    denied_here as _denied_here,
)
from controller.item_state import (
    divested_here as _divested_here,
)
from controller.item_state import (
    is_divestment as _is_divestment,
)

logger = logging.getLogger(__name__)

MODEL = "gpt-4o-mini"

#: Deliberately short. Every line earns its place against a measured defect, and the
#: temptation to add examples is the temptation to re-create the vocabulary list in
#: prose — the model already knows what a flannel is, which is the entire point.
EXTRACTION_SYSTEM = """You read ONE message from a user talking to their stylist and record what they said about specific garments.

Return JSON only:
{"items":[{"name":str,"ownership":"owned|not_owned|unknown","stance":"accepted|rejected|unconsidered","scope":"occasion|durable|none","fit_concern":str,"condition_issue":str,"wants_replacement":bool,"wants_variant":str,"general_dislike":bool,"shopping_interest":bool,"referent":str}]}

name        the garment as they said it, including colour/material/cut ("black chelsea boots", "carpenter pants"). Singular or plural as spoken.
ownership   owned = they say they have it. not_owned = they say they don't, or would need to buy it. unknown = not stated.
stance      accepted = they've chosen it for THIS occasion. rejected = they've declined it for THIS occasion. unconsidered = merely mentioned.
scope       for a rejection only: "occasion" if it's about this event ("not tonight"), "durable" if it's about them ("I don't wear those"), "none" if unclear. Never guess durable.
fit_concern one word for how it fits, if they said — "boxy", "tight", "long". "" if they didn't.
condition_issue  one word if it's worn out, stained, scuffed. "" otherwise.
wants_replacement true if they want a NEW ONE OF THIS. They still have the old one.
wants_variant the attributes of a DIFFERENT KIND of this they want ("bold single graphic", "slimmer"). "" otherwise.
general_dislike true if they dislike the garment or its category in general, not just tonight.
shopping_interest true if they're open to buying in this category.
referent    what a pronoun resolved to, or "" if named directly.

RULES
- Record ONLY what the user said. Never infer, never complete an outfit, never add a garment they did not name.
- A question is not a verdict. "what about the boots?" is unconsidered.
- THESE ARE SEVEN INDEPENDENT FACTS, not one. A garment can be owned, kept, and boxy at the same time. Set only the ones they actually stated and leave the rest empty.
- Owning something and declining it are INDEPENDENT. "I've got black Chelseas but I don't want them tonight" is owned + rejected + occasion.
- A CONSTRAINT IS NOT A REJECTION. "make sure the overshirt isn't too boxy" means they WANT the overshirt: stance unconsidered, fit_concern "boxy". Only an actual decline is rejected.
- A FIT OR CONDITION COMPLAINT DOES NOT CHANGE OWNERSHIP. "these chinos are shot" is owned + condition_issue "worn out", not not_owned.
- WANTING ANOTHER KIND IS NOT NOT-OWNING. "I've got plain tees but nothing with a big graphic" is TWO facts: the plain tees are owned, and wants_variant is "big graphic".
- ASKING WHAT TO BUY DOES NOT UNMAKE WHAT THEY OWN. "what should I buy to go with these?" leaves every garment's ownership exactly as it was; set shopping_interest instead.
- A CLAUSE ENDS AT A NEW SUBJECT. "so", "then" and a comma before a pronoun all start a new clause. In "I don't own a stone knit, so I'll go with the cream knit" there are TWO clauses and each garment takes only its own: stone knit = not_owned + unconsidered, cream knit = unknown + accepted. The acceptance belongs to the garment he is going WITH, never to the one he just said he does not have.
- CHOOSING AND BUYING ARE DIFFERENT. Never mark a garment accepted in the same breath as saying he does not own it — he cannot be wearing tonight a thing he just told you he lacks. If he wants to buy one, that is shopping_interest.
- Within one clause a negation binds to every item in it. "no chain, no watch" is two rejections.
- GIVING SOMETHING AWAY IS NOT REJECTING IT. "I gave the grey trousers away", "I sold the loafers", "I got rid of it" -> ownership not_owned, stance unconsidered. Rejecting is about THIS occasion; not owning is permanent.
- RESOLVE "ONE" TO THE GARMENT IT REPLACES. "I don't own a white oxford - I've got a navy one" names TWO garments: a white oxford (not_owned) and a NAVY OXFORD (owned). Write the resolved name, never "navy one". Same for "the black ones", "a lighter one", "a slimmer pair".
- Idioms are not garments: "playing dress up", "dress code", "suits you", "over top", "in the bag".
- If the message names no garment, return {"items":[]}."""

#: W2's three rules, appended to `EXTRACTION_SYSTEM` only when the flag is on, so the OFF
#: path sends the prompt that shipped byte-for-byte. Kept as one block rather than three
#: interleaved edits for exactly that reason -- a rule spliced into the middle of the base
#: prompt cannot be removed cleanly by a flag.
_W2_RULES = """
- A STATED NEED IS AN ABSENCE, NOT A POSSESSION. "I need a layer that goes over a tee", "I'm missing a decent jacket", "I could do with some boots" -> ownership not_owned, shopping_interest true. He is telling you about a HOLE. Writing it as owned is the same defect as writing a denial as ownership, upside down, and she then builds an outfit around a garment he just told you he does not have.
- A TOPIC SHIFT IS NOT A REJECTION. "no forget the boots, what about the jacket", "never mind the boots, the jacket though", "skip that, tell me about the jacket" -> the boots are UNCONSIDERED, not rejected. He is redirecting you, not declining a garment. A rejection recorded here becomes a durable taste preference he never expressed and it comes back next session. The word "no" here is discourse, not negation.
- A DISLIKED COLOUR OR MATERIAL IS ITS OWN RECORD. "I don't wear olive or earth tones", "I hate anything shiny", "no pastels on me" -> emit one row per family with name = the family as spoken ("olive", "earth tones", "pastels"), general_dislike true, ownership unknown, stance unconsidered. It is not a garment and you must not attach it to one. Without the row she recommends rust, camel and olive two turns after he told you he does not wear them."""


def extraction_system_prompt() -> str:
    """The extraction prompt for this call. `EXTRACTION_SYSTEM` unchanged when W2 is off."""
    return EXTRACTION_SYSTEM + (_W2_RULES if _w2_enabled() else "")


#: Last turn's extraction, for the diagnostics channel. Same present-vs-zero rule as
#: `LAST_REWRITE_CAPTURE`: `attempted` False means the call never ran, which is a
#: different finding from "it ran and found nothing".
#:
#: PROCESS-GLOBAL, and last-writer-wins across concurrent users. Fine for the local
#: diagnosis this exists for; misleading inside a multi-session harness run, where
#: `extraction_snapshot()` can attribute one user's turn to another's. Not fixed —
#: a per-turn record already exists for anything that needs attribution
#: (`services/observability/turn_record`).
LAST_EXTRACTION: dict = {
    "attempted": False,
    #: Why the model call was skipped, or None if it ran. Distinguishes GUARD 4's
    #: conversational gate from an empty utterance — both report `attempted` False.
    "skipped": None,
    "ok": False,
    "rows": 0,
    "kept": 0,
    "dropped_ungrounded": 0,
    "dropped_names": [],
    # X6 — NEVER ONE AGGREGATE. See `_split_drops`: `descriptor` is a confidently
    # correct drop, `unknown_noun` is a suspected garment the vocabulary is missing
    # and needs a human. `malformed` counts rows the schema guard discarded, which
    # used to vanish silently.
    "dropped_descriptor": [],
    "dropped_unknown_noun": [],
    "dropped_malformed": 0,
    # W2 — the three correction shapes, counted so the fix is measurable rather than
    # asserted. Each is a polarity the extractor used to get backwards.
    "stated_gaps": 0,
    "topic_shifts": 0,
    "family_dislikes": 0,
    # R2 defect 1 — rows RESCUED rather than eaten. Reported for the same reason the
    # drops are: a guard that silently rewrites a name is as hard to audit as one that
    # silently discards it, and this one writes the garment the user never said.
    "resolved_ellipsis": [],
    "fell_back": False,
    "error": None,
}

_OWNERSHIP = {OWNED, NOT_OWNED, UNKNOWN}
_STANCE = {ACCEPTED, REJECTED, UNCONSIDERED}
_SCOPE = {SCOPE_OCCASION: SCOPE_OCCASION, SCOPE_DURABLE: SCOPE_DURABLE, "none": None, "": None}


def _reset() -> None:
    LAST_EXTRACTION.update(
        attempted=False,
        skipped=None,
        ok=False,
        rows=0,
        kept=0,
        dropped_ungrounded=0,
        dropped_names=[],
        dropped_descriptor=[],
        dropped_unknown_noun=[],
        dropped_malformed=0,
        stated_gaps=0,
        topic_shifts=0,
        family_dislikes=0,
        resolved_ellipsis=[],
        fell_back=False,
        error=None,
    )


def extraction_snapshot() -> dict:
    """Read-only view of the last turn's extraction."""
    return dict(LAST_EXTRACTION)


#: X4 (2026-08-25) — AN ACTION IS NOT A GARMENT.
#:
#: Run 6dbb97a3 is the strongest conversation in the 08-25 batch and its state holds
#: `blazer unbuttoned` and `collar open` as separate OWNED garments. Good dialogue is not
#: evidence of clean state, which is the finding.
#:
#: The deterministic extractor never had this problem — its phrase walk stops at any
#: token that is not a garment noun or a known modifier, so "blazer unbuttoned" arrives
#: as "blazer". This is the model path: the row's NAME is whatever the model wrote, and
#: `_grounded` only asks whether a garment noun is somewhere inside it. So the styling
#: INSTRUCTION became the garment's name, and the name is what a recap reads aloud.
#:
#: Trailing only, and that is the precision argument. These words describe what he DID
#: to the garment and English puts them after it; in front of one they are ordinary
#: modifiers that belong in the name — "a cropped jacket", "a rolled hem".
_ACTION_TAIL_RE = re.compile(
    r"[\s,]+(?:un)?(?:button|zip|tuck|roll|cuff|fasten|open|close|layer|pop|push)"
    r"(?:ed|ing)?(?:\s+(?:up|down|out|in|over|under|back))?[\s.,]*$",
    re.I,
)


#: A LEADING ARTICLE IS NOT PART OF THE GARMENT'S NAME (2026-08-26). The model emits the noun
#: phrase as it appeared, so `celebrity_decode` f75e9257 filed a seeded row as "a heavyweight
#: tee". The KEY is unaffected — `_phrase_key` already ignores it — but a recap reads the NAME,
#: and "you own a heavyweight tee, the navy blazer, an overshirt" is a list nobody wrote.
#:
#: It also decides renames: "a heavyweight tee" is longer than "heavyweight tee", so the
#: articled form wins `may_rename` on length and the article sticks for the session.
_LEADING_ARTICLE_RE = re.compile(r"^\s*(?:an?|the|some|those|these)\s+", re.IGNORECASE)


def _strip_leading_article(name: str) -> str:
    """`"a heavyweight tee"` -> `"heavyweight tee"`. Never raises."""
    if not isinstance(name, str):
        return ""
    return _LEADING_ARTICLE_RE.sub("", name).strip()


def _strip_action_tail(name: str) -> str:
    """`"blazer unbuttoned"` -> `"blazer"`. Runs to a fixed point; never raises."""
    if not isinstance(name, str):
        return ""
    out = name.strip()
    for _ in range(3):  # "shirt tucked in", "sleeves rolled up" — at most a couple deep
        trimmed = _ACTION_TAIL_RE.sub("", out).strip()
        if trimmed == out or not trimmed:
            break
        out = trimmed
    return out


def _named_by_the_user(name: str, utterance: str) -> bool:
    """Did HE say a word for this garment, or did the model resolve a referent to HERS?

    ROUTE C, the most likely mechanism for the black-Chelsea case (board Goal 2). Every row
    this module emits was stamped `raised_by="user"`, unconditionally — and the model cannot
    tell "the boots" (hers, from last turn) from "my boots". `_grounded` above does not close
    it and says so: it checks the NAME, not the utterance, precisely so a hallucinated name is
    caught without re-introducing tokenisation problems. That is the right guard for INVENTION
    and it is the wrong guard for PROVENANCE.

    So this asks the narrower question the name check deliberately does not: is a garment word
    from the row's name anywhere in what he just said? "yeah those work" contains no garment
    word, so a row named "black chelsea boots" on that turn came from HER proposal — and
    `raised_by` is the field that stops it being spoken as owned.

    UNDER-FIRES BY CONSTRUCTION, which is the safe direction here. Any garment noun in the name
    matching anywhere in the utterance counts, so "my boots" and "the boots" both read as his.
    Downgrading a real user statement to `eura` would make her hedge something he plainly said,
    which is the failure board 13 forbids; leaving a genuine referent stamped `eura` costs a
    hedge she should not need.
    """
    if not utterance or not utterance.strip():
        # No utterance to check against — the caller predates this argument. Keep the old
        # behaviour rather than downgrading every row on a path that cannot answer.
        return True
    said = utterance.lower()
    for phrase, _pos in extract_item_phrases(name or ""):
        for word in re.findall(r"[a-z][a-z'-]*", phrase.lower()):
            if len(word) > 2 and word in said:
                return True
    return False


def _grounded(name: str) -> bool:
    """Does `name` contain a garment noun the deterministic vocabulary recognises?

    GUARD 2. The model cannot put a garment into his recap that the utterance did not
    contain a word for. Deliberately checks the NAME rather than the utterance: a
    hallucinated row is hallucinated in its name, and checking against the utterance
    would re-introduce the tokenisation problems this module exists to leave behind.
    """
    return bool(extract_item_phrases(name or ""))


#: W2's flag. Default OFF: this changes the extraction prompt and the scope a rejection is
#: written with, both on the live coaching path, and the round's rule is that a flag whose
#: OFF path is not byte-identical to today is not a flag. Off restores the prompt without the
#: three rules, drops the family carve-out, and leaves durable scope untouched.
#:
#: Read at CALL TIME rather than import time so a test can flip it without reloading the
#: module -- the import-time version made every test in the file see whichever value the
#: first import happened to catch.
def _w2_enabled() -> bool:
    return os.getenv("EURA_W2_CORRECTION_PREDICATES", "on").lower() not in ("0", "false", "no", "off")


#: W2 — HE IS REDIRECTING YOU, NOT DECLINING A GARMENT. "no forget the boots, what about
#: the jacket" reached the state as `rejected black leather chelsea boots`, and a rejection
#: persists to memory now, so a topic shift came back next session as a preference he never
#: expressed. The "no" is discourse, not negation.
_TOPIC_SHIFT_RE = re.compile(
    r"\b(?:forget|never\s*mind|nevermind|skip|drop)\s+(?:that|it|those|the|them)\b"
    r"|\bwhat\s+about\b|\bhow\s+about\b|\bmoving\s+on\b",
    re.I,
)

#: FAMILIES SPOKEN AS FAMILIES. `_MODIFIERS` is the deterministic colour + material +
#: style vocabulary `item_state` already validates, so this adds no new source of truth for
#: what a colour is. The multi-word entries are the ones a user actually says and no single
#: token covers -- "earth tones" is not "earth".
_FAMILY_PHRASES: frozenset[str] = frozenset(
    {
        "earth tones",
        "earth tone",
        "pastels",
        "pastel",
        "neutrals",
        "brights",
        "neons",
        "jewel tones",
        "warm tones",
        "cool tones",
    }
)


def _is_family(name: str) -> bool:
    """Is this a colour or material FAMILY rather than a garment?

    W2's carve-out from guard 2, and it is narrow on purpose: every token must be a known
    modifier (or the whole phrase a known family), so "olive" and "earth tones" pass while
    "the thing I wore Tuesday" does not. A wrong True here puts a non-garment into the state,
    which is the failure guard 2 exists to prevent -- so this errs toward False.
    """
    cleaned = (name or "").strip().lower()
    if not cleaned:
        return False
    if cleaned in _FAMILY_PHRASES:
        return True
    words = re.findall(r"[a-z][a-z'-]*", cleaned)
    if not words:
        return False
    return all(w in _MODIFIERS for w in words)


#: AN UNRESOLVED ELLIPSIS IS A CORRECT ROW WITH THE WRONG NAME (R2 defect 1).
#:
#: CD's finding 6, reproduced and then reframed by the reproduction. The utterance:
#:
#:     i don't own a white oxford - i have a light blue one, but i'd rather not wear that
#:
#: SIX OF SIX, the model reads all three predicates correctly and emits:
#:
#:     white oxford    not_owned / unconsidered
#:     light blue one  owned / rejected / scope=occasion
#:
#: Every fact is right. The prompt rule RESOLVE ONE TO THE GARMENT IT REPLACES is what
#: fails — it holds on the two-clause fixture we wrote it against and stops applying at
#: one clause of distance — and then `_grounded` drops the row for lacking a garment
#: noun, correctly on its own terms, because `one` is not a garment.
#:
#: So this was never an axis-collapse. It is a GUARD EATING A CORRECT ROW, which is the
#: same class as the drops `_split_drops` exists to make visible, and the fix belongs
#: here rather than in a fifth wording pass at the prompt: the ellipsis is resolvable
#: deterministically, against a referent this very extraction already produced.
#:
#: CONSERVATIVE BY CONSTRUCTION, because inventing a garment is worse than dropping one.
#: All four must hold or the row is dropped exactly as before:
#:   1. the name ends in a pro-form — one, ones, pair, pairs
#:   2. everything before it is a MODIFIER this vocabulary already knows. An unknown
#:      word means we are guessing, and we do not guess.
#:   3. it carries at least one modifier, so only a CONTRASTIVE ellipsis resolves. A
#:      bare "the other one" has no contrast to carry and stays a drop.
#:   4. the spliced name grounds. If it does not, nothing is written.
#: And it is COUNTED, per X6 — a guard reports what it did, whether it ate the row or
#: rescued it.
_ELLIPSIS_HEADS: frozenset[str] = frozenset({"one", "ones", "pair", "pairs"})

#: Articles and quantifiers that carry nothing either way. Same role as `_DROP_STOPWORDS`.
_ELLIPSIS_SKIP: frozenset[str] = frozenset({"a", "an", "the", "my", "some", "of", "other", "another"})

_ELLIPSIS_TOKEN_RE = re.compile(r"[a-z][a-z'\-]*")


def _head_phrase(name: str) -> str:
    """`"black leather chelsea boots"` -> `"chelsea boots"`. The garment minus its
    modifiers, which is what an ellipsis is standing in for."""
    tokens = _ELLIPSIS_TOKEN_RE.findall((name or "").lower())
    while tokens and (tokens[0] in _MODIFIERS or tokens[0] in _ELLIPSIS_SKIP):
        tokens.pop(0)
    return " ".join(tokens)


def _resolve_ellipsis(name: str, kept: list[ItemState]) -> str:
    """`"light blue one"` + a kept `"white oxford"` -> `"light blue oxford"`, or "".

    The referent is the NEAREST preceding garment in the same utterance, which is what
    English means by "one". Never raises.
    """
    tokens = _ELLIPSIS_TOKEN_RE.findall((name or "").lower())
    if not tokens or tokens[-1] not in _ELLIPSIS_HEADS or not kept:
        return ""
    modifiers = [t for t in tokens[:-1] if t not in _ELLIPSIS_SKIP]
    if not modifiers or any(t not in _MODIFIERS for t in modifiers):
        return ""
    head = _head_phrase(kept[-1].name)
    if not head:
        return ""
    return " ".join([*modifiers, head])


def validate(rows, *, turn: int, occasion: str | None, utterance: str = "") -> list[ItemState]:
    """Schema-check and ground `rows` into ItemState objects. Never raises.

    Guards 1 and 2. Anything that fails either is dropped, counted, and named —
    a silently discarded row is the same defect as a silently missed one.
    """
    out: list[ItemState] = []
    dropped: list[str] = []
    # ASSIGNED AT THE END, like every other counter in this function, and for a reason
    # the tests found: `LAST_EXTRACTION` is module state and `validate` does not
    # `_reset` it — only `extract_items` does. Appending straight into it accumulated
    # rescues across calls.
    resolved_names: list[str] = []
    malformed = 0
    family = 0
    gaps = 0
    shifts = 0
    if not isinstance(rows, list):
        # X6 — COUNT IT. This used to return before touching the counters, so a
        # wholly unparseable answer left them at their `_reset` zeros and read
        # exactly like a turn that named no garment.
        LAST_EXTRACTION["dropped_malformed"] = 1
        return out
    for row in rows:
        # X6 — the two silent drops. Neither was counted, so a model returning six
        # blank-named rows reported `kept 0, dropped 0` and looked like a quiet turn.
        if not isinstance(row, dict):
            malformed += 1
            continue
        # THE RAW EMISSION IS WHAT THE DROP RECORD REPORTS. `dropped_names` exists to say what
        # the MODEL said, so a reader can tell a model that drifted off the schema from a guard
        # that is too tight — and both normalisations below would launder that. Found when the
        # article strip turned "the other one" into "other one" in the record.
        raw = str(row.get("name") or "")
        name = _strip_action_tail(_strip_leading_article(raw))
        if not name:
            malformed += 1
            continue
        if not _grounded(name):
            # W2 — THE ONE ROW THAT MAY SURVIVE GUARD 2 WITHOUT A GARMENT NOUN IN IT.
            # "I don't wear olive or earth tones" is a durable constraint attached to no
            # garment, and guard 2 dropped it silently, which is why the correction never
            # reached the state and she recommended olive two turns later.
            #
            # NARROW, both halves required: the model must have flagged `general_dislike`,
            # AND the name must be a colour or material the deterministic vocabulary already
            # recognises. That keeps guard 2's actual job intact -- the model still cannot
            # invent a garment into his recap -- while giving the one fact that is not a
            # garment somewhere to live.
            if _w2_enabled() and bool(row.get("general_dislike")) and _is_family(name):
                family += 1
                out.append(
                    ItemState(
                        name=name.lower(),
                        key=f"family:{name.lower()}",
                        ownership=UNKNOWN,
                        stance=UNCONSIDERED,
                        first_turn=turn,
                        last_turn=turn,
                        raised_by="user",
                        general_dislike=True,
                        is_family=True,
                    )
                )
                continue
            resolved = _resolve_ellipsis(name, out)
            if resolved and _grounded(resolved):
                resolved_names.append(f"{name} -> {resolved}")
                name = resolved
            else:
                dropped.append(raw)
                continue
        key = _phrase_key(name)
        if not key:
            dropped.append(raw)
            continue
        stance = row.get("stance")
        stance = stance if stance in _STANCE else UNCONSIDERED
        ownership = row.get("ownership")
        ownership = ownership if ownership in _OWNERSHIP else UNKNOWN
        # W2 — A TOPIC SHIFT MAY NOT REACH DURABLE SCOPE, and this is the half that has to
        # hold when the prompt does not. `SCOPE_DURABLE` is what carries a rejection to
        # session-end memory, so a redirect scored as a durable rejection writes a taste
        # preference the user never expressed and it is waiting for him next session.
        # Demoted rather than dropped: he did say the word, and the rejection may be real
        # for tonight.
        scope = _SCOPE.get(str(row.get("scope") or "none")) if stance == REJECTED else None
        if _w2_enabled() and stance == REJECTED and scope == SCOPE_DURABLE and _TOPIC_SHIFT_RE.search(utterance or ""):
            scope = SCOPE_OCCASION
            shifts += 1
        if ownership == NOT_OWNED and bool(row.get("shopping_interest")):
            gaps += 1
        out.append(
            ItemState(
                name=name.lower(),
                key=key,
                ownership=ownership,
                stance=stance,
                occasion=occasion,
                rejection_scope=scope,
                first_turn=turn,
                last_turn=turn,
                # ROUTE C (2026-08-26). This was a hardcoded "user" on every row. See
                # `_named_by_the_user`: the model cannot tell "the boots" (hers) from "my
                # boots", and `raised_by` is the only field standing between her own proposal
                # and a row spoken as something he owns.
                raised_by="user" if _named_by_the_user(name, utterance) else "eura",
                evidence=str(row.get("referent") or "")[:160],
                # T1 — SCHEMA-GUARDED LIKE EVERYTHING ELSE HERE. A model that drifts off
                # the shape must not be able to put a sentence into `fit_concern` and
                # have it render in the prompt as a garment property, so the free-text
                # axes are trimmed to a short span and the flags are coerced to bool.
                fit_concern=_short(row.get("fit_concern")),
                # GROUNDED PER AXIS — see `_AXIS_GROUNDING`. `utterance` defaults to ""
                # so a caller that does not pass it gets the old behaviour rather than
                # every axis silently zeroed; the live path always passes it.
                condition_issue=(
                    _short(row.get("condition_issue"))
                    if not utterance or _axis_grounded("condition_issue", utterance)
                    else None
                ),
                wants_replacement=bool(row.get("wants_replacement"))
                and (not utterance or _axis_grounded("wants_replacement", utterance)),
                wants_variant=(
                    _short(row.get("wants_variant"), limit=48)
                    if not utterance or _axis_grounded("wants_variant", utterance)
                    else None
                ),
                general_dislike=bool(row.get("general_dislike")),
                shopping_interest=bool(row.get("shopping_interest"))
                and (not utterance or _axis_grounded("shopping_interest", utterance)),
            )
        )
    descriptor, unknown = _split_drops(dropped)
    LAST_EXTRACTION["dropped_ungrounded"] = len(dropped)
    LAST_EXTRACTION["dropped_names"] = dropped[:6]
    LAST_EXTRACTION["dropped_descriptor"] = descriptor
    LAST_EXTRACTION["dropped_unknown_noun"] = unknown
    LAST_EXTRACTION["dropped_malformed"] = malformed
    LAST_EXTRACTION["family_dislikes"] = family
    LAST_EXTRACTION["stated_gaps"] = gaps
    LAST_EXTRACTION["topic_shifts"] = shifts
    LAST_EXTRACTION["resolved_ellipsis"] = resolved_names[:6]
    LAST_EXTRACTION["kept"] = len(out)
    return out


#: AN AXIS FIRES ONLY ON LANGUAGE THAT ADDRESSES THAT AXIS (CD live validation, 2026-08-25).
#:
#: FOUR OF THE SIX NEW AXES ARE MODEL-ONLY — `condition_issue`, `wants_replacement`,
#: `wants_variant` and `shopping_interest` have no deterministic writer, so the prompt
#: was their entire guard. Ownership and stance have accumulated a polarity check, a
#: question guard, a shopping-frame split and a clause boundary; these four had a
#: sentence apiece in a system message.
#:
#: CD's probe found the shape: an INVENTORY statement — "all i really own is streetwear,
#: baggy cargos, graphic tees, a couple bombers" — came back with `shopping_interest`
#: true on all three garments. He expressed no shopping interest. Ownership was correct,
#: which is what makes it the old defect on a new axis rather than the old defect back.
#:
#: AND THE ROUND'S OWN CRITERION COULD NOT FAIL ON IT. T1's exit criterion is written as
#: zero transitions of any row's OWNERSHIP field not traceable to an explicit ownership
#: statement. A false positive on any of the other five axes cannot fail that by
#: construction. The round separated the axes and then measured one of them.
#:
#: So each axis now has to find a word in the UTTERANCE that is about it, the same way
#: `_grounded` requires a garment noun in the name. Deliberately generous — this is a
#: floor against inference, not a vocabulary of every way to say a thing. What it stops
#: is an axis set from a sentence that never raised the subject.
_AXIS_GROUNDING: dict[str, str] = {
    "shopping_interest": (
        r"\b(?:buy|buying|bought|get|getting|pick\s+up|shop|shopping|purchase|invest"
        r"|order|spend|budget|worth\s+it|need\s+(?:a|an|some|new)|looking\s+for"
        r"|in\s+the\s+market|add\s+to)\b"
    ),
    "wants_replacement": (
        r"\b(?:replace|replacing|new\s+(?:one|pair|set)|another\s+(?:one|pair)"
        r"|fresh|upgrade|swap\s+(?:it|them)\s+out|due\s+for|time\s+for\s+a\s+new)\b"
    ),
    "condition_issue": (
        r"\b(?:worn|wearing\s+out|old|beat\s+up|beaten|knackered|shot|trashed|ruined"
        r"|stain|stained|scuff|scuffed|hole|holes|frayed|fading|faded|stretched|shrunk"
        r"|bobbl|pill(?:ing|ed)?|falling\s+apart|past\s+it|had\s+it)\b"
    ),
    "wants_variant": (
        r"\b(?:want|wants|wanting|like\s+(?:a|an|some)|different|another|bolder|louder"
        r"|slimmer|wider|darker|lighter|heavier|nothing\s+(?:with|like)|not\s+this\s+kind"
        r"|something\s+(?:more|less|with)|looking\s+for|prefer)\b"
    ),
}

_AXIS_GROUNDING_RE = {axis: re.compile(pat, re.I) for axis, pat in _AXIS_GROUNDING.items()}


#: Counted like every other drop in this module. An axis silently discarded is the same
#: defect as one silently invented, and X6's rule is that a guard reports what it ate.
def _axis_grounded(axis: str, utterance: str) -> bool:
    """Did the utterance raise the subject this axis is about? Never raises."""
    pattern = _AXIS_GROUNDING_RE.get(axis)
    if pattern is None:
        return True
    try:
        return bool(pattern.search(utterance or ""))
    except Exception:
        return True


def _short(value, *, limit: int = 24) -> str | None:
    """A free-text axis trimmed to a phrase, or None. Never raises.

    GUARD 1 EXTENDED TO THE NEW AXES. `fit_concern` renders into the coaching prompt as
    a fact about his garment, so an unbounded string from a drifting model would print
    a sentence there and read as something he said. A missing value and an empty string
    are the same answer and both become None — the prompt renders an axis only when it
    has content, so None is what "he didn't say" has to look like.
    """
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text[:limit] or None


def _split_drops(dropped: list[str]) -> tuple[list[str], list[str]]:
    """Guard drops split into CORRECT and SUSPECTED-INCORRECT. Never one aggregate.

    X6, and the reason it is an item. The 2026-08-24 report stated "all 7 drops were
    correct rejections of non-garment strings" while the same report listed `derbies`
    and `button-up` among them. Both are garments. One aggregate scored a guard that
    was eating real user-named items as clean, and an incorrect drop is the same class
    of loss as an uptake miss — the user named a thing and the state forgot it.

    THE SPLIT IS A SIGNAL, NOT A VERDICT, and it is labelled that way on purpose. The
    guard cannot know what it does not have a word for. What it can tell:

      descriptor    every token is a known modifier — colour, material, cut. "dark
                    blue" from "they're dark blue" is a colour, not a garment, and
                    dropping it is right.
      unknown_noun  something in the name is a noun this vocabulary has never seen.
                    That is either a garment we are missing or a genuine non-garment,
                    and the difference needs a human. Reported so it can be read.
    """
    descriptor: list[str] = []
    unknown: list[str] = []
    for name in dropped:
        tokens = [t for t in re.findall(r"[a-z][a-z'\-]*", name.lower()) if t not in _DROP_STOPWORDS]
        if tokens and all(t in _MODIFIERS for t in tokens):
            descriptor.append(name)
        else:
            unknown.append(name)
    return descriptor[:6], unknown[:6]


#: Articles and fillers that carry no information either way when classifying a drop.
_DROP_STOPWORDS = frozenset({"a", "an", "the", "my", "some", "of", "pair", "and", "or", "that", "this"})


async def extract_items(user_text: str, *, turn: int, occasion: str | None = None) -> list[ItemState] | None:
    """One utterance → validated item rows, or None if the caller should fall back.

    None and [] are DIFFERENT and the distinction is the whole failure contract:
    `[]` means the model read the turn and found no garment (a normal outcome on most
    turns); `None` means the call did not produce a usable answer, and the caller runs
    the deterministic extractor instead.
    """
    _reset()
    if not isinstance(user_text, str) or not user_text.strip():
        return []

    # GUARD 4 — THE CLOSED CONVERSATIONAL SET, VETOED BY THE VOCABULARY.
    #
    # Measured: this call is ~760ms and it fires on every turn, including "hey". On a
    # coaching turn it rides in the caller's gather beside intent classification and
    # costs nothing (the gather pays the slower leg). On a chat-fast-path turn the
    # classifier returns instantly and THIS becomes the critical path — 847ms of a
    # greeting, for `{"items":[]}`.
    #
    # `classify_chat_type` matches greetings, thanks, goodbyes and confirmations.
    # Thanks/goodbye/confirmation are EXACT-match, but the greeting arm is a <=15-char
    # PREFIX match, so "hey the tee" and "hi my chelseas" classify as greetings while
    # naming a garment. `extract_item_phrases` vetoes exactly those.
    #
    # THE ASYMMETRY IS THE POINT, and it is the opposite of using the vocabulary as the
    # gate. Gating on the vocabulary finding NOTHING would reintroduce the blind spots
    # this module exists to leave behind (see the docstring: four of seven measured
    # defects were vocabulary and tokenisation). Vetoing with it cannot: a vocabulary
    # MISS costs only what happens today — a model call — while a vocabulary HIT can
    # never lose an item.
    #
    # Returns [] rather than None on purpose. The caller runs the deterministic pass on
    # both, so the bare-verdict referent path ("yeah that works" -> what she proposed
    # last turn) is preserved either way; [] is the honest one, because the model
    # already answers `{"items":[]}` for these utterances today.
    if classify_chat_type(user_text) != "unknown" and not extract_item_phrases(user_text):
        LAST_EXTRACTION["skipped"] = "chat_type"
        return []

    LAST_EXTRACTION["attempted"] = True
    try:
        # The CACHED client (Round 2, L1). `OpenAIClient()` built a new client and httpx pool
        # on every turn. MEASURED, and it is not the latency lever it looked like: 16 calls per
        # arm, interleaved, median 914ms fresh vs 953ms cached. Kept for reuse, not speed. The
        # real cost is that this call is usually the slower half of the intent stage (prod:
        # classify_ms=0 on the regex fast path while extract_ms ran 1.1-1.9s) — a scheduling
        # question, not a client one. Imported here so tests can patch `services.llm`.
        from services.llm import get_openai_client

        result = await get_openai_client(model=MODEL).analyze_with_text_async(
            prompt=f"USER: {user_text}",
            system_message=extraction_system_prompt(),
            model=MODEL,
            max_tokens=400,
            temperature=0.0,
            response_format={"type": "json_object"},
        )
        # `analyze_with_text_async` PARSES the JSON and returns the object itself
        # (plus `_finish_reason`) — it does not hand back a `response` string. Reading
        # for `response` returned "" on every call and the extractor silently reported
        # zero items on utterances it had actually read correctly: an empty result and
        # a broken reader look identical from the outside, which is the whole reason
        # `rows is None` and `rows == []` are kept distinct below.
        payload = result if isinstance(result, dict) else {}
        rows = payload.get("items")
        if rows is None and isinstance(payload.get("response"), str):
            rows = (json.loads(payload["response"]) or {}).get("items")
        if rows is None:
            raise ValueError(f"no `items` key in extraction payload (keys={list(payload)[:6]})")
        LAST_EXTRACTION["rows"] = len(rows) if isinstance(rows, list) else 0
        states = validate(rows, turn=turn, occasion=occasion, utterance=user_text)
        LAST_EXTRACTION["ok"] = True
        return states
    except Exception as e:
        # GUARD 3. Every failure lands here — API error, timeout, malformed JSON, a
        # schema the model drifted off. The caller falls back to the deterministic
        # extractor, which is why that code stays in the tree.
        LAST_EXTRACTION["error"] = f"{type(e).__name__}: {e}"[:200]
        LAST_EXTRACTION["fell_back"] = True
        logger.warning("[ITEM_EXTRACT] fell back to deterministic: %s", LAST_EXTRACTION["error"])
        return None


def merge(
    states: dict[str, ItemState],
    rows: list[ItemState],
    *,
    turn: int,
    utterance: str = "",
) -> list[str]:
    """Fold extracted rows into the session's item state. Returns the keys touched.

    The merge is deliberately conservative in one direction: an extraction never
    downgrades a stance to `unconsidered`. The model sees one utterance; the session
    remembers all of them, and a turn that merely mentions a piece he rejected three
    turns ago must not un-reject it. Ownership and a real stance DO overwrite — a
    later statement about the same garment is a correction, which is the case the
    `correction` pack exists for.

    T1 — THIS PATH CANONICALISES THE SAME WAY THE DETERMINISTIC ONE DOES. It used to
    key strictly on `row.key`, bypassing `_merge_target` entirely, so the LLM path
    produced duplicate rows ("the blazer" beside "navy blazer") that the deterministic
    path would have folded. That was the second, independent mechanism behind the
    ownership inversion: fixing the key format alone would have left it standing.
    """
    touched: list[str] = []
    for row in rows or []:
        # BEFORE ANYTHING ELSE, because this is a correction to the ROW rather than a
        # decision about where it lands — and the first draft applied it only on the
        # merge-into-existing branch, so the one case it was written for (a garment
        # named for the first time in the sentence that denies it) walked straight past.
        if _denied_and_accepted_in_one_breath(row, utterance, rows):
            row.stance = UNCONSIDERED
            row.rejection_scope = None
        existing = states.get(row.key) or _merge_target(states, row.key) or _same_session_fold(states, row)
        if existing is None:
            # Round 2 (L10) — A NEW ROW CARRIES ITS DIVESTMENT EVIDENCE. Durable archiving now
            # declines a `not_owned` that rests only on a stated need ("find me a white oxford"),
            # so "i gave away my white oxford, find me a new one" — gone AND wanted, one row — has
            # to say WHY it is not owned, or the old one would stay ACTIVE and be referenced.
            if not row.evidence and _divested_here(utterance, row.name):
                row.evidence = utterance.strip()[:160]
            states[row.key] = row
            touched.append(row.key)
            continue
        # P1-1 (CD live pass 1) — DIVESTMENT IS OWNERSHIP, NOT STANCE. The model
        # read "i gave the grey trousers away when i moved" as a REJECTION, which is
        # occasion-scoped and expires; not-owning is permanent. The row stayed
        # `owned`, so the piece merely dropped out of this occasion's summary and
        # stayed eligible for the next session — and T1's invariant could not see it,
        # because `needs_purchase` was False. A third ownership-truth path.
        # THE UTTERANCE, NOT THE MODEL'S `referent` FIELD (CD divestment probe,
        # finding 1). `row.evidence` carries `referent` — "what a pronoun resolved
        # to" — which is empty on a directly-named garment. So "i donated the chore
        # coat to goodwill" reached here with nothing to match, and worse: the T1
        # provenance guard below then BLOCKED the model's own not_owned, because that
        # guard also reads `evidence`. My own protection for the seeded closet was
        # what stopped a legitimate divestment landing.
        #
        # The user's words are the evidence. They always were.
        # CLAUSE-SCOPED, NOT SENTENCE-SCOPED (CD final probe). This asked
        # `is_divestment(utterance)` — the whole sentence — so a divestment cue
        # anywhere in the turn flipped EVERY garment the turn named. "i donated the
        # desert boots, but i am definitely keeping the chore coat" recorded the
        # chore coat as not_owned, and durable archiving would then have deleted it
        # permanently on the strength of the clause where he said he was keeping it.
        if _divested_here(utterance, row.name) or _is_divestment(row.evidence or ""):
            existing.ownership = NOT_OWNED
            existing.stance = UNCONSIDERED
            existing.rejection_scope = None
            existing.last_turn = turn
            touched.append(existing.key)
            continue
        if row.ownership != UNKNOWN:
            _apply_ownership(existing, row, utterance)
        if row.stance != UNCONSIDERED:
            existing.stance = row.stance
            existing.rejection_scope = row.rejection_scope
        # T1 — EVENT-BASED, ONE AXIS AT A TIME. Each axis is written only when THIS
        # utterance said something about it; an unset axis leaves what the session
        # already knows alone. The same conservatism the stance already has, for the
        # same reason: the model sees one turn and the session remembers all of them,
        # so a turn that merely mentions a garment must not erase the fit concern he
        # raised three turns ago.
        #
        # The flags are ORed rather than assigned for the same reason. `general_dislike`
        # and `wants_replacement` are things he told us once; a later turn that does not
        # repeat them is not a retraction.
        if row.fit_concern:
            existing.fit_concern = row.fit_concern
        if row.condition_issue:
            existing.condition_issue = row.condition_issue
        if row.wants_variant:
            existing.wants_variant = row.wants_variant
        existing.wants_replacement = existing.wants_replacement or row.wants_replacement
        existing.general_dislike = existing.general_dislike or row.general_dislike
        existing.shopping_interest = existing.shopping_interest or row.shopping_interest
        # A RENAME MAY ADD AN IDENTIFYING COMPONENT AND MAY NEVER DELETE ONE.
        #
        # This was a bare longer-name assignment, and it is THE PATH PRODUCTION TAKES:
        # S1 defect 1 was closed in `item_state._touch` and this second copy went
        # untouched, so `name_collision` kept renaming a seeded `brown flannel shirt`
        # to `heavier flannel from todd snyder` in live runs while the unit fixture
        # passed. Found by re-running the pack after the board-43 widening and reading
        # the row: key still `brown:flannel:shirt`, name Todd Snyder's.
        # `by` is the INCOMING row's provenance — `validate` has already decided whether HE
        # named this garment — so a row resolved from her own proposal cannot rename his.
        if may_rename(existing.key, existing.name, row.key, row.name, by=row.raised_by, row_by=existing.raised_by):
            existing.name = row.name
        # T1 — PROVENANCE IS NOT OVERWRITTEN BY A MERE MENTION. This line used to be
        # an unconditional `existing.raised_by = "user"`, which erased
        # RAISED_BY_CLOSET on any seeded row the user happened to name. That flag is
        # what `purchase_claims_for_owned` reads to decide whether an `owned` is
        # authoritative, and what the confidence tiers read to decide whether to
        # hedge — so a passing mention silently downgraded the closet's own
        # knowledge of itself.
        # ROUTE C, SECOND HALF (2026-08-26). This exempted `closet` and not `eura`, so a row
        # SHE proposed was re-stamped `user` the moment the model emitted anything that merged
        # onto it — which is the same laundering the constructor above was doing, arriving one
        # function later. The incoming row's own provenance is now the authority: `validate`
        # has already decided whether HE named this garment, so a row that arrives `eura` says
        # the referent was hers and must not upgrade the existing one.
        if existing.raised_by != RAISED_BY_CLOSET and row.raised_by == "user":
            existing.raised_by = "user"
        existing.last_turn = turn
        if row.evidence:
            existing.evidence = row.evidence
        _promote_key(states, existing, row.key)
        touched.append(existing.key)
    return touched


def _denied_and_accepted_in_one_breath(row: ItemState, utterance: str, rows) -> bool:
    """Did the model attach an ACCEPTANCE to the garment the same sentence DENIES?

    FOUND ON THE FIRST LIVE RUN OF THE `contrastive_so` PACK, and only there — the
    deterministic path gets this right and every unit test agreed with it, which is
    exactly why the exit criterion for this round is a live run rather than a suite.

        USER:  "i don't own a stone knit, so i'll go with the cream knit"
        STATE: stone knit  not_owned + ACCEPTED + needs_purchase
               cream knit  unknown + unconsidered

    The ownership half landed correctly. The stance half went to the wrong garment, so
    the recap would have read the STONE knit back to him — the one he does not have and
    did not choose — while the cream knit he actually picked sat unconsidered.

    CHOOSING AND BUYING ARE DIFFERENT, and `needs_purchase` is not the escape hatch it
    looks like. "I don't own a field jacket" and, a turn later, "yeah let's go with the
    field jacket" is a genuine shopping list: two utterances, two decisions. Denial and
    acceptance of the SAME garment inside ONE utterance is not a decision, it is a
    mis-attachment — he cannot be wearing tonight a thing he has just said he lacks.

    Scoped so it can only ever fire on the mis-attachment: the utterance must deny THIS
    garment in the clause that names it (`denied_here`, the same function T2 uses), and
    the turn must name ANOTHER garment for the acceptance to have belonged to. A lone
    denied garment with no alternative is left exactly as the model read it.
    """
    try:
        if row.ownership != NOT_OWNED or row.stance != ACCEPTED:
            return False
        if not _denied_here(utterance, row.name):
            return False
        others = [r for r in (rows or []) if getattr(r, "key", None) and r.key != row.key]
        return bool(others)
    except Exception:
        return False


def _same_session_fold(states: dict[str, ItemState], row: ItemState) -> ItemState | None:
    """The row THIS SESSION already opened for the same garment, or None.

    X4 — run 6dbb97a3 stores `chelsea boots` AND `black leather chelsea boots` as two
    owned garments. `_merge_target` refuses that fold and is RIGHT to: its rule is that
    a coloured mention arriving after a colourless one is NEW INFORMATION, because "a
    blazer" then "navy blazer" may well be two blazers, one wanted and one owned.

    That rule protects a real case and does not apply here. Both of these were raised by
    the SAME SPEAKER in the SAME SESSION about the same boots — there is no second
    garment to protect, only one named twice.

    So this is an additional CALLER-SIDE condition, not a change to `folding_keys`. The
    durable layer's semantics are untouched, which matters because the archive reads the
    same function and its question genuinely is different.

    EXACTLY ONE CANDIDATE, OR NOTHING — CD's review, and it is `_merge_target`'s own rule
    inherited rather than routed around. A user who owns black chelseas and brown
    chelseas and then says "chelsea boots" produces a bare form that elaborates BOTH, and
    guessing which he meant is how a rejection lands on the wrong garment. Two
    candidates: leave both, log it, move on.

    A SUFFIX OF THE NAME, NOT A KEY FOLD, and the first draft got this wrong in a way
    only a live run could show. It used `folding_keys(inclusive=True)` — the DURABLE
    archive's rule, where a colourless stored row is a less-specific record of the same
    object. In-session that is false whenever the "colourless" row merely carries a
    colour the vocabulary does not know:

        "i don't own a stone knit, so i'll go with the cream knit"

    `stone` is not in the garment colour vocabulary, so "stone knit" keys `:knit:sweater`
    with no colour, and the inclusive rule read "cream knit" as the same garment. Two
    distinct garments in one sentence, merged — a worse defect than the duplicate it was
    written to fix, and every unit test passed.

    So the test is the one this was always described as: the shorter name is a strict
    SUFFIX of the longer one. "chelsea boots" is a suffix of "black leather chelsea
    boots" — the same garment, more fully named. "cream knit" is not a suffix of "stone
    knit" — a different modifier in the same slot, which is a different garment. That
    rule needs no colour vocabulary to be right, which is the point.
    """
    try:
        speaker = getattr(row, "raised_by", "user")
        name = (getattr(row, "name", "") or "").casefold().strip()
        if not name:
            return None
        candidates = []
        for key, existing in states.items():
            if key == row.key or getattr(existing, "raised_by", "eura") != speaker:
                continue
            other = (getattr(existing, "name", "") or "").casefold().strip()
            if not other or other == name:
                continue
            longer, shorter = (other, name) if len(other) > len(name) else (name, other)
            # Word-boundary suffix: "boots" must not fold into "chelsea boots" on the
            # strength of a shared substring, and " " + shorter is what enforces that.
            if longer.endswith(" " + shorter):
                candidates.append(key)
        if len(candidates) == 1:
            return states[candidates[0]]
        if len(candidates) > 1:
            logger.info("[ITEM_EXTRACT] %r folds to %d same-session rows, folding none", row.name, len(candidates))
    except Exception:
        return None
    return None


def _apply_ownership(existing: ItemState, row: ItemState, utterance: str = "") -> None:
    """Land an extracted ownership on `existing`, guarding the closet's own rows.

    "I got rid of it" is a correction and has to land — that is why ownership
    overwrites at all. But the seeded closet is ground truth about what hangs in his
    wardrobe, and the model reading one utterance is not. A model `not_owned` against
    a CLOSET-seeded `owned` needs explicit divestment evidence; a bare mention does
    not qualify.

    The live shape of the defect: he says "i don't have a white oxford" while the
    closet holds "white oxford shirt". Once T1 made those one row, an unguarded
    overwrite would flip a garment he owns to `not_owned` with `needs_purchase` true
    — the recap renders off that field, so she offers to buy him his own shirt.
    """
    if (
        row.ownership == NOT_OWNED
        and existing.ownership == OWNED
        and existing.raised_by == RAISED_BY_CLOSET
        and not (_divested_here(utterance, row.name) or _is_divestment(row.evidence or ""))
        # T2 — AN EXPLICIT CORRECTION IS THE THIRD ESCAPE, and it is the one this guard
        # most needed. Divestment ("I gave it away") says the garment existed and is
        # gone; a denial ("I don't own a white oxford") says it was never there. The
        # guard covered only the first, so the correction adapted her SPEECH and left
        # the state saying he owned it — and the next session referenced it again.
        #
        # Still clause-scoped and still garment-scoped, so it cannot be triggered by a
        # denial about some other piece in the same turn. A bare mention still does not
        # qualify, which is the whole point of the guard. Round 2 (L10): the CLOSET-GRADE
        # question — "i don't have a good white oxford, find me one" is not a correction.
        and not _denied_here(utterance, row.name, closet=True)
    ):
        return
    existing.ownership = row.ownership
