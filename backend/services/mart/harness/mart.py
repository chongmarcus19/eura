"""The Mart — the app's feed-page surface as ONE object holding user STATE.

Founder structure (MART_SURFACE_SPEC, board #194) + CD #200 (Marcus-directed, CANONICAL,
supersedes #195): the Mart is one object that owns the user's state and is the SHARED
CONTRACT both the harness and (later) the app render. The harness drives this object and
renders `snapshot()`; the frontend is a second client of the SAME object (consume the
JSON, POST signals back). Object-first so "bring it over to the app" = expose it via a
REST route + swap the state store, NOT a rewrite.

THE MART IS FEEDBACK-ONLY (CD #200) — it is NOT a search surface. Asks ("find me Doc
Martens") live in the COACHING session (which already ships shop_for_item), never here.
The mart is where Eura BRINGS things to you (the curated feed) and you SHAPE what she
brings. Four signals:

    1. TYPED FEEDBACK   apply_feedback(text)  — the ONLY text input. Broad direction
                        ("less streetwear, more old-money") AND specific card reactions
                        ("I don't like that jacket"). Utility voice; feed regens.
    2. EXPLICIT POSITIVE apply_signal("positive", ref) — like a card/look: strengthen
                        affinity + add to the SAVED COLLECTION; feed regens.
    3. EXPLICIT NEGATIVE apply_signal("negative", ref) — not-my-style: taste rejection;
                        feed regens.
    4. IMPLICIT INTEREST apply_signal("interest", ref) — a tap/open: weak aggregate
                        positive; accumulates, does NOT regen on its own.

Saved collection: explicit-positive items persist beyond the weekly feed cycle (latent
purchase intent). They leave on buy / out-of-stock / manual remove.

Two rules keep the object app-portable (the founder's object-first goal):
  - TRANSPORT-AGNOSTIC — no HTML/MCP/REST in here. Renderers wrap `snapshot()`.
  - PERSISTENCE-AGNOSTIC — state hydrates from `state=` and serializes via `snapshot()`,
    so the harness runs on the local sim dict and prod swaps in Marcus's DB
    (user_needs / taste ledger) behind the same contract.

The conservative-nudge mechanism (CD #195/#200): a local nudge LEDGER projected onto the
need_generator profile each regen — one soft signal, repeated signals compound to a hard
avoid. `need_generator` and the base persona are never mutated. See `effective_profile`.

LANE (CD #200): the mart owns the surface, the signal intake, the regen, and the LOCAL
sim state. Marcus owns the durable write-through (the coaching session's ask -> user_needs
lifecycle; feedback -> taste ledger). Those are seams, not built here.

DEFERRED to the cadence simulator (not this phase): no-repeat WEEKLY drops (a drop shows
new items; saved persist separately) and the weekly/dirty-flag cadence — both are drop-
level behaviour layered on top of this intake.

Every LLM/search seam is injectable so the whole loop runs fully offline in tests.
"""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from services.mart.harness.identity import collapse, normalize_key, product_identity

logger = logging.getLogger(__name__)

Completer = Callable[[str], Awaitable[str]]

# `undo` is a signal in the same sense the others are: it is something the user did to a card.
SIGNALS = ("positive", "negative", "interest", "undo")

# Conservative nudge: a broad `away` term (typed feedback "less streetwear") must be seen
# this many times before it promotes from a soft "less X" lean to a hard avoid (CD #195:
# "one comment is noted, repeated signals shift the approach"). An EXPLICIT negative
# (gesture) or a typed SPECIFIC dislike ("I don't like that jacket") is the stronger,
# deliberate signal and skips straight to a hard avoid.
#
# RETIRED FROM THE PROMOTION DOOR (R3 validation, CD board id 23 item 1b) and kept only as the
# historical name the comments below refer to. Promotion to `rejected` is now `Mart._is_rejected`,
# which reads the BAND and the SCORE — a count could not tell a soft dial-down from an elimination,
# and a repetition count of 2 is exactly what a duplicate tool call supplies for free. Nothing
# reads this constant to make a decision any more; if you are about to, read `_is_rejected` first.
PROMOTE_THRESHOLD = 2
# Implicit interest is the weakest signal — it only nudges once it's accumulated.
#
# R3 Pass E: RETIRED ON THE SCORE PATH, kept for the legacy prompt projection during the
# parallel-write period. Under continuous accumulation two taps IS +1.0 with no gate; keeping
# both mechanisms would make one tap simultaneously +0.5 and invisible.
INTEREST_THRESHOLD = 2

# --------------------------------------------------------------------------------------------
# The magnitude ladder (CD Pass E, Step 32/33 §2-3). A signal is a NUDGE WITH MAGNITUDE, not a
# binary switch: every signal writes a continuous score per target, and the rerank reads the
# accumulated value instead of saturating at ±1.
#
# Typed/spoken feedback outranks card gestures at every tier BY MAGNITUDE, which is the whole
# mechanism — a spoken elimination outweighs ten card likes without needing a priority rule.
W_GESTURE = 1.0  # a card like / dislike. Ambiguous per tap; 3 on one brand should be noticeable.

# R5 Pass E (36d) — A CARD DISLIKE ON A BRAND IS WORTH MORE THAN A CARD LIKE. Marcus, board id 59:
# "A user who dislikes a brand four times has given a clearer signal than someone who checked a box
# once at onboarding. The current system weights the onboarding checkbox at more than double."
#
# The ladder this produces, which is the behaviour being validated:
#   1-2 dislikes  -2.7 / -5.4   ranked lower, still eligible. D3 preserved.
#   3 dislikes    -8.1          crosses SCORE_DROP_AT (-8). The brand leaves retrieval.
#   4 dislikes    -10.8         clamps to SCORE_FLOOR, matching the typed eliminate band.
#
# 2.7 RATHER THAN 2.5, and the difference is not cosmetic. Board id 59 specified -2.5 and stated
# that three dislikes "crosses the -8 drop threshold" — but 3 x -2.5 is -7.5, and the predicate is
# `score <= SCORE_DROP_AT`, so -7.5 does not cross and suppression would have begun at the FOURTH
# dislike. Nothing would have failed; the ruling's own third row simply would not have happened.
# Flagged at board id 61, and Marcus approved 2.7 at id 62.
#
# ITS OWN CONSTANT, NOT A RETUNE OF W_GESTURE, per CD ruling 2a. The same constant is the positive
# like and is used on the tag channel; moving it globally would make a card LIKE worth 2.7 and shift
# a channel that was not on the ruling set. This is card-dislike-on-brand and nothing else — spoken
# negatives keep routing through W_SOFT / W_DIRECTION / W_ELIMINATION.
W_BRAND_DISLIKE = 2.7

W_INTEREST = 0.5  # a passive tap. Two ≈ one like, which is the intended equivalence.
# R4 Pass D (D1) — the CATEGORY affinity a like deposits beside its brand boost. Deliberately HALF
# the brand weight, per CD board id 21: "the category signal is lighter than the brand signal
# because a save is partly because of the brand and the category is a secondary read". Same
# magnitude as a passive tap, which is the right company for it — a save says a lot about the brand
# and only a little about the garment role.
W_CATEGORY = 0.5
W_SOFT = 3.0  # spoken soft preference — "Uniqlo isn't really my thing"
W_DIRECTION = 5.0  # spoken hard direction on a LANE — "less rugged workwear". A dial-down.
W_ELIMINATION = -10.0  # spoken elimination — "don't show me any more X"

# ASSIGNED, never added. "I said never" is not "ten small dislikes", and an assignment makes the
# ten-likes-immunity failure structurally impossible: a target cannot be walked below the floor by
# accumulation and then be un-eliminated by a single stray tap.
SCORE_FLOOR = -10.0

# Below this a BRAND target stops shipping (never a tag — see `droppable` in engine). This is a
# THRESHOLD ON A LIVE VALUE, not a latch: nothing is persisted as "blocked", the predicate is
# recomputed from the current score on every drop, so a later positive lifts the brand straight
# back. Section 1's "no signal is irreversible" is satisfied, not bent.
#
# The gap to SCORE_FLOOR is deliberate and is the entire reversibility budget: escaping an
# elimination needs a net +3 — exactly one spoken soft preference, or three card likes. A stray
# tap cannot undo an explicit "never show me this".
SCORE_DROP_AT = -8.0

# The floor ACCUMULATION can reach. Only an explicit `eliminate` — the user saying something
# absolute — may put a target at or below SCORE_DROP_AT (R3 validation, CD board id 23 item 1).
#
# Marcus's ruling is that "less" must not become "none" by repetition: before this, two `strong`
# dial-downs summed to -10 and the gate deleted the lane, which is indistinguishable from the
# "no more X" the user never said. Board id 22 measured the ladder — two `strong`s or three
# `soft`s crossed the threshold — and board id 21 proved a DUPLICATE TOOL CALL can supply the
# second one on its own. Any accumulation threshold a double-send can cross produces phantom
# eliminations, so accumulation stops one full band short of the door.
#
# NOTE ON THE NUMBER, because the ruling's own gloss disagrees with it. Board id 23 says "CAPS at
# SCORE_DROP_AT + 1 (i.e. -9)". The FORMULA and the INTENT ("never cross into REMOVE from
# accumulation alone") both give -7.0; the parenthetical -9 does not, because removal is
# `score <= SCORE_DROP_AT` and -9 <= -8. Implemented to the formula and the stated intent, and
# flagged back to CD rather than silently split.
ACCUM_FLOOR = SCORE_DROP_AT + 1.0

# R5 Pass E (36a/36d) — THE BRAND CHANNEL IS EXEMPT, and this reverses the ruling above for it.
#
# Marcus, board id 59: "A user who dislikes a brand four times has given a clearer signal than
# someone who checked a box once at onboarding. The current system weights the onboarding checkbox
# at more than double. That is backwards." So accumulation on a BRAND may reach removal, which is
# exactly what ACCUM_FLOOR was written to prevent on a LANE.
#
# THE TWO RULINGS DO NOT CONFLICT, because they are about different objects. The -7.0 cap exists
# because "less rugged workwear" must not become "no rugged workwear" by repetition — a lane is a
# direction and a direction has no natural zero. "I don't like Uniqlo" four times is not a direction;
# it is four statements about one brand, and the honest reading of the fourth is that the user means
# it. Board id 22's phantom-elimination hazard (a duplicate tool call supplying the second signal)
# also does not transfer: that was a SPOKEN path where one utterance could double-send, and this is
# a card gesture on four distinct products.
#
# SET TO SCORE_FLOOR rather than removed, which Marcus offered as equivalent ("removed, or set to
# -10"). Keeping the clamp in place preserves the MONOTONIC property `_score` documents — a term an
# eliminate already put at -10, hit with a further negative, must stay at -10 and never be lifted.
# Deleting the clamp for brand would drop that guarantee along with the cap.
ACCUM_FLOOR_BRAND = SCORE_FLOOR

# R5 Pass E (Marcus, board id 71/74) — WHERE THE BRAND LEDGER STARTS TOUCHING RETRIEVAL.
#
# Marcus: one dislike is too aggressive. A card tap is ambiguous between "not this brand" and "not
# this item" and is far more often the second — which is D3's whole point: card gestures are ITEM
# dislikes and the brand effect is EMERGENT from accumulation. "Eligible" is a claim about the
# SERVED FEED, not only the pool.
#
# WHY IT MUST EQUAL SCORE_DROP_AT, and this is a structural argument rather than a tidy one.
# `select_brands` returns an OR-FILTER passed whole to the search: membership is all that reaches
# SerpAPI and order inside the list does nothing. So a fit penalty at the gate is never "ranked
# lower" — it is INVISIBLE (thin lane: sweatpants keeps a brand at -5.4) or TOTAL (deep shelf:
# outerwear, boots and belts all drop it at -2.7), at any magnitude. A threshold anywhere but the
# drop threshold therefore creates a band whose INTENT is soft and whose EFFECT is binary.
#
# "RANKED LOWER BUT ELIGIBLE" ALREADY EXISTS one layer down: `engine._candidate_score` reads
# `brand_scores` directly on the post-fetch reorder, on both halves. This constant does not build a
# soft band — it removes a hard one standing in front of the soft band that was always there.
#
# ITS OWN CONSTANT, NOT DERIVED (CD's condition). It equals SCORE_DROP_AT for a REASON — one door,
# not two — and that is the opposite of the ACCUM_FLOOR case, where the coupling to SCORE_DROP_AT
# was arithmetic and turned out to need breaking. If the weight ever moves, this is re-ruled rather
# than recomputed.
BRAND_GATE_AT = -8.0


def _accum_floor(kind: str) -> float:
    """The floor ACCUMULATION may reach on this channel — R5 Pass E (36d).

    Per-channel because permanence is per-channel: a taste direction evolves and a brand preference
    is durable. See ACCUM_FLOOR_BRAND for why the two rulings are compatible rather than in tension.
    """
    return ACCUM_FLOOR_BRAND if kind == "brand" else ACCUM_FLOOR


# Score at or above which a brand is STRONG enough to reach taste tier +2 — the top sort tier, and
# the tier that survives the prior-drop rotation demote (feed._rotate_picks).
#
# RAISED FROM 3.0 TO 5.0 (Marcus, board id 10). At 3.0 three card taps reached tier +2, and tier +2
# means "wins the top slot of every need it enters" — measured, that took 3-4 of 7 feed slots off
# three taps. §2 says a gesture is a gentle nudge, "clearly noticeable" at three; noticeable should
# not mean winning every pool.
#
# At 5.0 three likes land at tier +1 (a real preference that reorders, but does not sweep) and tier
# +2 costs five likes, or one spoken STRONG preference, or a mix. That also restores the ladder's
# intent: spoken feedback reaching the top tier in one sentence while gestures have to accumulate.
SCORE_STRONG = 5.0

# No-repeat window (CD #229 D1): an exact product shown in the last N drops is excluded from
# the next drop, then RESURFACES — versus the old exclude-forever set that STARVED the feed
# (board #227: the 8-week run froze at wk5, change_rate 1.0->0.0, zero new items). N=2 kills the
# repeat users notice (the same product two drops running) while keeping the catalog un-burned.
NO_REPEAT_WINDOW = 2


# ---------------------------------------------------------------------------
# Typed-feedback parse (LLM, injectable completer — offline-testable seam)
# ---------------------------------------------------------------------------


@dataclass
class Feedback:
    """A parsed typed-feedback message: taste leans + any specific dislikes."""

    toward: list[str] = field(default_factory=list)  # lean INTO (affinity)
    away: list[str] = field(default_factory=list)  # broad lean AWAY (soft, compounds)
    target_negative: list[str] = field(default_factory=list)  # specific dislike ("that jacket"/"not Nike")
    # R5 Pass F (F1) — brand ADJACENCY asks, which are questions rather than preferences.
    # `[{"brand": "Filson", "edge": "lateral"}]`. Kept off `toward` deliberately: OBSERVED in the
    # Pass C Cole probe, "who else makes stuff like Filson" wrote Filson to toward, the reply
    # confirmed a Filson preference, and the next drop served a Filson cap. The user asked who ELSE.
    adjacent: list[dict[str, str]] = field(default_factory=list)
    # R5 Pass F (F2) — a stated PRICE CEILING, as a number. `[{"ceiling": 100.0, "category": ""}]`,
    # empty category meaning every category. OBSERVED in the Pass C Cole probe: "nothing over 100
    # dollars please" put the literal STRING into the rejection ledger, no numeric enforcement
    # followed, and items over the stated ceiling kept serving.
    budget: list[dict[str, Any]] = field(default_factory=list)
    # R3 Pass E — term -> SIGNED magnitude, parsed from the strength axis. Additive: the three lists
    # above keep their exact shape, so every existing consumer is untouched and the magnitude
    # channel is purely extra. Empty when the magnitude classifier is off, and `apply_feedback`
    # then falls back to the soft tier for every term.
    weights: dict[str, float] = field(default_factory=dict)
    # M1 (board id 5 decision (a), option B) — terms that POINTED at something in the drop
    # ("this brand", "the first one") instead of naming a taste. `[{"term": ..., "kind": ...}]`.
    #
    # ITS OWN BUCKET, for the same reason `adjacent` has one: a reference is a QUESTION, not a
    # preference. It must never reach `toward`/`away` — that is board #6 P1, where a raw card
    # string became a taste direction the generator was asked to steer by — and it must not be
    # silently deleted either, which is what produced the dead-end reply this closes.
    references: list[dict[str, str]] = field(default_factory=list)
    # Gate 3a — which away terms the keep-clause repair moved into toward. Carried rather than
    # only logged: a silent repair is the same mistake as a table whose evidence lives in a log
    # line nobody reads, just pointing the other way.
    polarity_moved: list[str] = field(default_factory=list)
    # Board id 11/16 — a price nudge with NO NUMBER ("too expensive"). Separate from `budget`,
    # which is strictly numeric ceilings; see `_as_price_direction`.
    price_direction: list[dict[str, str]] = field(default_factory=list)
    # Board id 5 / 18 — a dated EVENT the drop should serve ("a wedding in September"). Its own
    # bucket for the same reason as `adjacent` and `budget`: it is a CONSTRAINT on what to propose,
    # not a taste. CLAUDE.md is explicit that Taste Ledger extraction never infers preference from
    # an occasion request — a man buying a suit for one wedding has not become a suit person.
    occasions: list[dict[str, str]] = field(default_factory=list)
    # Board id 23/26 — how the message FELT, when it named nothing. "not my style", "meh", "these
    # just feel off" are all clearly negative and carry no term at all; before this the classifier
    # had no way to say so, because every other field needs something to point at.
    sentiment: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


def _feed_brands(feed: dict[str, Any] | None) -> list[str]:
    """Brand/source/look names visible in the current feed — context so a typed reaction
    ('I don't like that jacket') can resolve to a concrete target."""
    if not feed:
        return []
    names: list[str] = []
    for e in feed.get("feed", []) or []:
        if e.get("type") == "look":
            names.append(e.get("name"))
            for it in e.get("items", []) or []:
                names += [it.get("brand"), it.get("source")]
        else:
            names += [e.get("brand"), e.get("source")]
    seen: set[str] = set()
    out: list[str] = []
    for n in names:
        n = (n or "").strip()
        if n and n.lower() not in seen:
            seen.add(n.lower())
            out.append(n)
    return out[:20]


def build_feedback_prompt(message: str, *, feed_brands: list[str] | None = None) -> str:
    """Pure + deterministic given (message, feed_brands) — doubles as a cache key.

    R4 Pass C: `EURA_MART_MAGNITUDE_CLASSIFIER` is baked ON and the pre-classifier prompt is
    deleted. The flag shipped ON by config default, so this IS the behaviour prod has been running;
    the losing branch is gone rather than left reachable by a now-missing env var.
    """
    return _build_magnitude_prompt(message, feed_brands=feed_brands)


# R3 Pass E §2 — the strength vocabulary the classifier emits, and what each is worth.
# Names, not numbers, in the prompt: a model asked to pick a label is far steadier than one asked
# to pick a magnitude, and it keeps the ladder tunable here without touching the prompt.
STRENGTH_WEIGHTS: dict[str, float] = {
    "soft": W_SOFT,  # a preference, hedged or comparative — not absolute
    "strong": W_DIRECTION,  # a clear dial-down / dial-up of a whole lane
    "eliminate": abs(W_ELIMINATION),  # explicit, absolute — NEGATIVE ONLY
    # "direction" was the first name for the middle tier and it CAUSED A SIGN INVERSION: the word
    # collides with the toward/away axis, and asked to label "a little less denim would be good"
    # with a strength called `direction`, the model put denim in TOWARD — dialling UP the thing the
    # user asked to reduce. The shipped prompt gets that sentence right, so this was a regression
    # the new prompt introduced, caught before it shipped. Kept as an alias so any response still
    # carrying the old label maps to the same weight rather than silently degrading to soft.
    "direction": W_DIRECTION,
}
DEFAULT_STRENGTH = "soft"


def _build_magnitude_prompt(message: str, *, feed_brands: list[str] | None = None) -> str:
    """The 4-way strength classifier (R3 Pass E, Step 4 — pending founder review per ruling R-C).

    The shipped prompt cuts on direction and SCOPE. This adds STRENGTH as a third axis, because
    magnitude is the whole mechanism by which spoken feedback outranks a card tap: there is no
    priority rule anywhere, a spoken elimination simply weighs more than ten likes.

    The boundary that matters, and the one to review hardest, is `direction` vs `eliminate`. A
    dial-down must NOT eliminate — "some Red Wing in a post-pivot feed is correct" — and an
    elimination must actually stop the brand shipping. Everything else is recoverable; a false
    `eliminate` removes a brand off one sentence.
    """
    ctx = ""
    if feed_brands:
        ctx = (
            "\nBrands/items currently in the feed (resolve 'this'/'that one' to one of these): "
            f"{', '.join(feed_brands)}\n"
        )
    return (
        "You parse a user's TYPED FEEDBACK in Eura's mart. The mart shows a CURATED feed "
        "(Eura's proactive picks); the feedback box is how the user shapes it. The message is "
        "ALWAYS feedback (never a search request — that lives in the coaching session). Extract "
        "the taste direction AND how strongly it was stated.\n"
        f"{ctx}\n"
        "Return ONLY a JSON object. Every entry in `toward` and `away` is "
        '{"term": "...", "strength": "..."}:\n'
        '{"toward": [], "away": [], "target_negative": [], "adjacent_to": [], "budget": [], '
        '"price_direction": [], "occasions": [], "sentiment": "positive"|"negative"|"neutral"}\n\n'
        "DECIDE IN THREE STEPS, IN THIS ORDER.\n\n"
        "STEP 0 — SEPARATE THE TARGET FROM THE REASON. Most feedback names a TARGET and gives a "
        "REASON for it. ONLY THE TARGET BECOMES A TERM. A reason never becomes a term of its own, "
        "and it is never glued onto the target.\n"
        "- The TARGET is the thing they want more or less OF.\n"
        "- The REASON is why. It usually follows because, since, so, their X, that works for, "
        "that holds up, with, for.\n"
        "\"I don't like Uniqlo, their shirts don't fit me\" -> TARGET Uniqlo, REASON the shirts "
        "don't fit. Emit Uniqlo. DO NOT emit shirts — the user is not rejecting shirts, they are "
        "explaining Uniqlo.\n"
        '"running shoes that work for flat feet" -> TARGET running shoes, REASON flat feet. Emit '
        '"running shoes". DO NOT emit "flat feet", and DO NOT emit "running shoes for flat feet".\n'
        '"Lululemon, their pants are too tight on me" -> TARGET Lululemon, REASON the pants are '
        "too tight. Emit Lululemon. DO NOT emit pants.\n"
        "KEEP THE TERM SHORT — the thing itself, usually one to three words. If your term is "
        "longer than that, you have probably swallowed the reason into it.\n"
        "A term is only a garment or category when the user is talking ABOUT that garment "
        '("fewer sneakers"). A garment mentioned inside a reason is not a term.\n\n'
        "STEP 1 — WHICH LIST. This is about MORE vs LESS and nothing else. Settle it before you "
        "think about strength at all.\n"
        '- toward: the user wants MORE of it ("more old-money", "love earth tones", '
        '"I prefer premium"). ASKING FOR SOMETHING IS WANTING MORE OF IT: "show me boots", '
        '"I need running shoes", "find me a good chore coat" are all `toward`. Never return an '
        "empty result for a message that names something the user wants.\n"
        '- away: the user wants LESS of it, or none. ANY phrasing carrying "less", "fewer", '
        '"too much", "not into", "stop", "no more" puts the term in `away` — however softly it is '
        'worded, and whatever approving words surround it. "a little less denim would be good" is '
        "`away`, because the user wants less denim; the friendly tone does not make it a positive.\n"
        '- target_negative: a SPECIFIC item or attribute rejected ("I don\'t like that jacket", '
        '"no logos") — the item/attribute named, NOT a whole brand. Plain strings, no strength.\n'
        "- adjacent_to: the user is asking WHO ELSE is like a brand, not saying they want more of "
        "it. This is a QUESTION about the brand, not a preference for it. Entries are "
        '{"brand": "...", "edge": "..."} with no strength. Three edges:\n'
        '    "lateral"    — similar to it, same level. "who else makes stuff like X", '
        '"anything similar to X", "brands like X", "more in that vein as X".\n'
        '    "budget"     — the same idea for less money. "cheaper than X", '
        '"something like X but affordable", "a budget version of X".\n'
        '    "aspiration" — a step up from it. "a step up from X", "nicer than X", '
        '"if I wanted to spend more than X".\n'
        "  THE BRAND GOES IN `adjacent_to` AND NOWHERE ELSE. Do not also put it in `toward` — "
        "asking who else makes something like X is not asking for more X.\n"
        '  "more X" / "I love X" is a PREFERENCE and belongs in `toward`, never here. The tell is '
        "whether the user is asking to be shown OTHER brands.\n"
        "- budget: a stated PRICE CEILING, as a NUMBER. Entries are "
        '{"ceiling": <number>, "category": "<category or empty>"}. No strength, no currency symbol, '
        "just the number.\n"
        '    "nothing over 100 dollars" -> {"ceiling": 100, "category": ""}\n'
        '    "keep shoes under 200" -> {"ceiling": 200, "category": "shoes"}\n'
        "  A ceiling is NOT a rejection. Do NOT also put the price phrase in `away` or "
        "`target_negative` — those hold taste, not numbers.\n"
        "  Only emit this when the user states an actual NUMBER. No number -> `price_direction`.\n"
        "- price_direction: the user says the prices are wrong but gives NO number. Entries are "
        '{"move": "cheaper"|"pricier", "category": "<category or empty>"}.\n'
        '    "too expensive" / "these are pricey" -> {"move": "cheaper", "category": ""}\n'
        '    "these shoes are too expensive" -> {"move": "cheaper", "category": "shoes"}\n'
        '    "show me nicer stuff" / "these look cheap" -> {"move": "pricier", "category": ""}\n'
        "  A price complaint is NOT a taste rejection. Do NOT also put it in `away` — the user is "
        "not rejecting the GARMENT, they are objecting to what it costs.\n"
        "  If they gave a number, it is a `budget` ceiling and does NOT also go here.\n"
        "- occasions: a specific EVENT or TRIP they need clothes for. Entries are "
        '{"occasion": "<the event>", "when": "<their words for when, or empty>"}.\n'
        '    "I have a wedding coming up" -> {"occasion": "wedding", "when": ""}\n'
        '    "I\'ve got a wedding in September" -> {"occasion": "wedding", "when": "September"}\n'
        '    "going to Italy next month" -> {"occasion": "trip to Italy", "when": "next month"}\n'
        '    "need something for a job interview" -> {"occasion": "job interview", "when": ""}\n'
        "  AN OCCASION IS NOT A TASTE. Do NOT also put it in `toward` — needing a suit for one "
        "wedding does not mean he wants more suits in general. Emit the EVENT only, never the "
        "garment he might need for it: that is our job, not his.\n"
        '  A vague mood is not an occasion. "something for the weekend" is not an event.\n'
        '- sentiment: how the message FEELS overall — "positive", "negative" or "neutral". '
        "Judge the whole message, not the terms.\n"
        '    "not my style" / "meh" / "these all feel off" -> "negative"\n'
        '    "I love this" / "these are great" -> "positive"\n'
        '    "nothing over $100" / "more streetwear" -> "neutral" (a direction, not a verdict)\n'
        "  ALWAYS set this, even when every other field is empty — a message that names nothing "
        "can still be plainly happy or plainly unhappy, and that is the whole point of the "
        "field.\n\n"
        "STEP 2 — HOW HARD THEY SAID IT. Three values:\n"
        '- "soft": hedged, comparative or mild. "isn\'t really my thing", "not my favorite", '
        '"a bit too loud", "a little less", "maybe slightly fewer", "I\'m not sure about".\n'
        '- "strong": stated plainly, no hedge. Reduces or increases, does NOT remove. '
        '"less rugged workwear", "more tailored", "way more colour".\n'
        '- "eliminate": explicit and absolute. The user wants it GONE, not reduced. '
        '"stop showing me X", "no more X", "never show me X again", "don\'t show me any more X", '
        '"I never want to see X".\n\n'
        'THE BOUNDARY THAT MATTERS: "less X" is "strong" — they want less of it, not none of it, '
        'and some X should still appear. "no more X" is "eliminate" — it stops entirely. Unsure '
        'between the two? Choose "strong": under-reacting costs the user one more sentence, while '
        "removing a brand they still wanted looks like a decision they never made.\n"
        'A HEDGE DOWNGRADES, IT NEVER FLIPS. "a bit", "a little", "maybe", "slightly", "kind of" '
        'make a statement "soft" rather than "strong" — they never move it out of `away`.\n'
        'Only `away` may be "eliminate". A positive is at most "strong" — "only show me X" is '
        '"strong", never an eliminate.\n\n'
        "EXAMPLES:\n"
        "'less streetwear, more old-money' -> "
        'toward=[{"term":"old-money","strength":"strong"}], '
        'away=[{"term":"streetwear","strength":"strong"}]\n'
        "'a little less denim would be good' -> "
        'away=[{"term":"denim","strength":"soft"}]\n'
        "'Uniqlo isn't really my thing, I prefer more premium brands' -> "
        'toward=[{"term":"premium","strength":"soft"}], '
        'away=[{"term":"Uniqlo","strength":"soft"}]\n'
        "'these are a bit too flashy' -> "
        'away=[{"term":"flashy","strength":"soft"}]\n'
        "'stop showing me Nike' -> "
        'away=[{"term":"Nike","strength":"eliminate"}]\n'
        "'no more fast fashion' -> "
        'away=[{"term":"fast fashion","strength":"eliminate"}]\n'
        "'less rugged workwear, I want more tailored and refined pieces now' -> "
        'toward=[{"term":"tailored","strength":"strong"},'
        '{"term":"refined","strength":"strong"}], '
        'away=[{"term":"rugged workwear","strength":"strong"}]\n'
        "'I don't like that jacket' -> target_negative=['jacket']\n"
        "'I do not like Uniqlo, their shirts do not fit me, stop showing me Uniqlo' -> "
        'away=[{"term":"Uniqlo","strength":"eliminate"}]   '
        "(shirts is the REASON, not a second rejection)\n"
        "'running shoes that work for flat feet' -> "
        'toward=[{"term":"running shoes","strength":"strong"}]   '
        "(flat feet is the REASON; the user wants running shoes, they are not rejecting them)\n"
        "'Show me boots that work for wide feet' -> "
        'toward=[{"term":"boots","strength":"strong"}]\n'
        "'More jackets that hold up in the rain' -> "
        'toward=[{"term":"jackets","strength":"strong"}]\n'
        "'Less J.Crew, their blazers are cut too boxy' -> "
        'away=[{"term":"J.Crew","strength":"strong"}]\n'
        "'who else makes stuff like Filson' -> "
        'adjacent_to=[{"brand":"Filson","edge":"lateral"}]   '
        "(NOT toward Filson — they asked who ELSE)\n"
        "'anything similar to Taylor Stitch but cheaper' -> "
        'adjacent_to=[{"brand":"Taylor Stitch","edge":"budget"}]\n'
        "'what would be a step up from Uniqlo' -> "
        'adjacent_to=[{"brand":"Uniqlo","edge":"aspiration"}]\n'
        "'more Filson' -> "
        'toward=[{"term":"Filson","strength":"strong"}]   '
        "(a plain preference, NOT an adjacency ask)\n"
        "'nothing over 100 dollars please' -> "
        'budget=[{"ceiling":100,"category":""}]   '
        "(a NUMBER, not a rejection — nothing goes in `away`)\n"
        "'too expensive' -> "
        'price_direction=[{"move":"cheaper","category":""}]   '
        "(no number, so not a budget — and NOT a taste rejection either)\n"
        "'these boots are way too pricey' -> "
        'price_direction=[{"move":"cheaper","category":"boots"}]   '
        "(nothing goes in `away` — they object to the price, not to boots)\n"
        "'these all look kind of cheap, show me nicer' -> "
        'price_direction=[{"move":"pricier","category":""}]\n'
        "'I have a wedding coming up' -> "
        'occasions=[{"occasion":"wedding","when":""}]   '
        "(nothing in `toward` — he has not become a suit person)\n"
        "'I've got a wedding in September, show me things for that' -> "
        'occasions=[{"occasion":"wedding","when":"September"}]   '
        "(`things` is filler, not a term)\n"
        "'heading to Italy in the spring' -> "
        'occasions=[{"occasion":"trip to Italy","when":"spring"}]\n'
        "'I'd spend more on boots than tees' -> "
        "budget=[]   (no number stated)\n\n"
        f'Message: "{message}"'
    )


async def _default_completer(prompt: str) -> str:
    from services.llm.task_completer import complete

    return await complete("intent_classification", prompt, max_tokens=250, temperature=0.1)


def _as_list(v: Any) -> list[str]:
    if isinstance(v, list):
        return [_term_of(x) for x in v if _term_of(x)]
    if isinstance(v, str) and v.strip():
        return [v.strip()]
    return []


def _term_of(x: Any) -> str:
    """The term out of either shape the classifier can emit — a bare string (legacy prompt, or a
    model that ignored the new field) or `{"term": ..., "strength": ...}`."""
    if isinstance(x, dict):
        return str(x.get("term") or "").strip()
    return str(x).strip()


# R5 Pass F (F1). The edge names the classifier may emit, and the one it falls back to.
# LATERAL IS THE FALLBACK because it is the least-committal answer to a mis-labelled ask: showing a
# same-level neighbour when the user wanted a cheaper one is a weaker answer, while showing a
# luxury house to someone who asked for a budget option is a wrong one.
_ADJACENCY_EDGES: frozenset[str] = frozenset({"lateral", "budget", "aspiration"})
_DEFAULT_EDGE = "lateral"

# R5 Pass F (F4) — how a neighbour set was derived. `graph` is founder-authored adjacency; `catalog`
# is a lane read off the seed merchant's own products and mapped onto vouched brands. The NAMES are
# equally vouched either way; the RELATIONSHIP CLAIM is not, which is the whole reason this is
# recorded rather than collapsed.
_ADJACENCY_SOURCES: frozenset[str] = frozenset({"graph", "catalog"})
_DEFAULT_SOURCE = "graph"

# The sentence each edge earns. DRAFT COPY, PENDING VOICE SIGN-OFF — the mechanism is settled, the
# wording is Marcus's. Each says the same three things: the question was understood, the seed brand
# is not being ordered up, and the answer is coming in the next drop.
_ADJACENCY_PHRASING: dict[str, str] = {
    "lateral": "I'll find you some brands like {brand}",
    "budget": "I'll find you something like {brand} for less",
    "aspiration": "I'll find you a step up from {brand}",
}

# R5 Pass F (F4) — THE HEDGED HALF. Marcus ruled at board id 62: yes, light hedge. A Catalog-derived
# neighbour set reads differently from a graph-authored one, because the two make claims at
# different confidence. "Patagonia is adjacent to Filson" is authored; "Patagonia is like Some Indie
# Co" is inferred this turn from what that merchant happens to list today, which is perishable
# signal under the confidence-governance rule.
#
# LIGHT is the ruling and light is what this is: one leading clause, no apology, and the promise
# itself is unchanged. She is not less useful on this path, she is honest about how she knows.
#
# "from what I can see of them" — deliberately NOT "from their catalog", "from what the index
# returned", or any phrasing that names the retrieval layer. `eura_persona._PHRASE_SUPPRESSION_TAIL`
# is explicit that internal names for how a read was computed are not words a stylist says, and F3
# was the whole pass that removed the last of them.
#
# DRAFT COPY, PENDING VOICE SIGN-OFF, on the same bucket-four precedent the lines above carry.
_ADJACENCY_PHRASING_CATALOG: dict[str, str] = {
    "lateral": "From what I can see of {brand}, I'll find you some brands in that vein",
    "budget": "From what I can see of {brand}, I'll find you something in that vein for less",
    "aspiration": "From what I can see of {brand}, I'll find you a step up",
}


def _as_adjacency(v: Any) -> list[dict[str, str]]:
    """Parse the `adjacent_to` list. Tolerant in the same way `_term_of` is — a model that emits a
    bare brand string still yields a usable lateral ask rather than nothing.

    THE BRAND IS NOT RESOLVED HERE. It stays the user's own word and is slugged at the LOOKUP, per
    the Pass B do-not-regress item: canonicalisation at the lookup, never at storage.
    """
    if not isinstance(v, list):
        return []
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for x in v:
        brand = str(x.get("brand") or "").strip() if isinstance(x, dict) else str(x).strip()
        if not brand:
            continue
        edge = str(x.get("edge") or "").strip().lower() if isinstance(x, dict) else ""
        if edge not in _ADJACENCY_EDGES:
            edge = _DEFAULT_EDGE
        key = f"{brand.lower()}|{edge}"
        if key in seen:
            continue
        seen.add(key)
        out.append({"brand": brand, "edge": edge})
    return out


def _as_budget(v: Any) -> list[dict[str, Any]]:
    """Parse the `budget` list into `[{"ceiling": float, "category": str}]`.

    A CEILING MUST BE A POSITIVE NUMBER. A model that emits "100 dollars", "$100" or "under 100"
    gets the number pulled out of it; one that emits something with no number at all is dropped,
    because the whole point of F2 is that a ceiling is enforceable and a phrase is not.
    """
    if not isinstance(v, list):
        return []
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for x in v:
        raw = x.get("ceiling") if isinstance(x, dict) else x
        if isinstance(raw, bool):  # bool is an int subclass, and True as a ceiling is nonsense
            continue
        try:
            ceiling = float(raw)
        except (TypeError, ValueError):
            m = re.search(r"\d+(?:\.\d+)?", str(raw or ""))
            if not m:
                continue
            ceiling = float(m.group())
        if ceiling <= 0:
            continue
        category = str(x.get("category") or "").strip().lower() if isinstance(x, dict) else ""
        if category in seen:
            continue
        seen.add(category)
        out.append({"ceiling": ceiling, "category": category})
    return out


# HOW LONG AN OCCASION LIVES, COUNTED IN DROPS — not in days.
#
# THE RULING I OWE CD (board id 4 / 18). An occasion is the first thing this ledger has held that
# genuinely EXPIRES: a September wedding is not a weak preference in October, it is over, and
# `decay_score` is the wrong shape for it — decay fades a signal towards irrelevance, while an
# event stops mattering on a date whether or not it faded.
#
# THE OBVIOUS ANSWER IS A DATE, AND I AM NOT TAKING IT. Read-time expiry against a wall clock makes
# feed output a function of when it was executed, which is exactly what `_decay_disabled` exists to
# suppress ("validation is 5-runs-averaged... unreproducible") and why board id 1 §9 rules a wall
# clock out of this harness. Taking it would mean a SECOND env flag suppressing a SECOND clock, and
# `adjacency_asks` and `budget_ceilings` already carry open persistence rulings — a third would be
# worse than the problem.
#
# SO: THE DROP IS THE UNIT. It is the mart's own cadence, it is already persisted (`drops_shown`),
# it needs no clock, and it is how the user actually experiences this — "you kept showing me
# wedding stuff" is counted in drops, not in days. Four is the weekly-drop model's month.
#
# THE STATED DATE IS NOT DISCARDED, it is just not the expiry mechanism. "September" rides along as
# TEXT on the occasion record and reaches the generation prompt, so the search is shaped by it
# ("wedding in September" proposes differently from "wedding next week") while the LIFETIME stays
# reproducible. What the date is FOR and what governs expiry are two questions, and conflating them
# is what forced the wall clock in the first place.
_OCCASION_WINDOW_DROPS = 4


_SENTIMENTS: frozenset[str] = frozenset({"positive", "negative", "neutral"})


def _as_sentiment(v: Any) -> str:
    """Parse `sentiment` into "positive" / "negative" / "" (neutral or unreadable).

    NEUTRAL AND UNREADABLE COLLAPSE TO THE SAME EMPTY STRING on purpose. Both mean "do nothing on
    this axis", and keeping them apart would invite a caller to treat a model that omitted the
    field as a deliberate neutral judgement, which it is not."""
    out = str(v or "").strip().lower()
    return out if out in _SENTIMENTS and out != "neutral" else ""


def _as_occasions(v: Any) -> list[dict[str, str]]:
    """Parse `occasions` into `[{"occasion": str, "when": str}]`.

    `occasion` is required and `when` is optional — "I have a wedding coming up" is a complete,
    actionable statement and must not be dropped for lacking a date. `when` is free TEXT, never
    parsed into one: we do not need to know which September, only to say it back to the generator.
    """
    if not isinstance(v, list):
        return []
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for x in v:
        raw = x.get("occasion") if isinstance(x, dict) else x
        occasion = _clean_term(str(raw or ""))
        if not occasion or _is_contentless(occasion):
            continue
        key = occasion.lower()
        if key in seen:
            continue
        seen.add(key)
        when = _clean_term(str(x.get("when") or "")) if isinstance(x, dict) else ""
        out.append({"occasion": occasion, "when": when})
    return out


# ONE STEP OF "too expensive", as a multiplier on the resolved ceiling. 0.75 is a quarter off —
# big enough that the next drop visibly moves, small enough that one comment does not relocate the
# user to a different market. It COMPOUNDS, like every other repeated signal here: saying it twice
# means it did not land hard enough the first time.
_PRICE_STEP = 0.75
# ...but not without end. Three steps is 0.42x, which is as far as a directionless nudge should be
# able to move a band on its own — past that the user is describing a different budget and should
# be asked for a number rather than guessed at.
_PRICE_STEPS_MAX = 3
# A floor so a compounded nudge cannot produce an unshoppable ceiling. Never allowed to RAISE a
# cap (see `_stepped_ceiling`) — a floor that pushed a $10 band up would be inventing budget the
# user never mentioned.
_PRICE_FLOOR = 20.0


def _stepped_ceiling(cap: float, steps: int) -> float:
    """A resolved ceiling, moved by `steps` of price direction. Pure; `steps` 0 -> unchanged.

    Positive steps mean CHEAPER (the "too expensive" direction), so the sign reads the way the
    user's sentence does rather than the way the multiplier does."""
    if not cap or not steps:
        return cap
    steps = max(-_PRICE_STEPS_MAX, min(_PRICE_STEPS_MAX, steps))
    out = cap * (_PRICE_STEP**steps)
    # The floor may lift the result, but never above where it started: on a band already under the
    # floor, "cheaper" leaves it alone instead of raising it.
    return max(out, min(_PRICE_FLOOR, cap))


# A PRICE DIRECTION with no number — "too expensive", "these are pricey", "show me nicer stuff".
# The complement of `_as_budget`, and the reason it is a separate channel: a ceiling is a NUMBER
# the user can be held to, and this is a nudge with no number in it at all. Folding a directionless
# entry into `budget` would break that field's whole contract ("a ceiling must be a positive
# number") for every consumer that reads it.
#
# MEASURED across the 15-message sweep (board id 10): "too expensive" returned a completely empty
# parse and wrote nothing, while "nothing over $80" worked perfectly. The prompt was explicitly
# telling the model to discard it — "has no number, so it is not a budget — leave it out entirely".
# Board id 11 pulled this forward ahead of occasion on the grounds that it is probably one of the
# most common things anyone types into that box, and it is a parser addition rather than a
# mechanism.
# "cheaper" / "pricier", NOT "lower" / "higher", and NOT under a key called `direction`.
#
# `test_the_prompt_never_names_the_strength_tier_after_the_sign_axis` caught the first draft of
# this, and it was right to. That pin exists because the strength tier was once called `direction`,
# which collides with the toward/away SIGN axis — asked to label "a little less denim would be
# good" with a strength called `direction`, the model put denim in TOWARD, stably, dialling UP the
# thing the user asked to reduce. A sign inversion is the worst failure shape available here
# because it produces a confident, well-formed parse that is exactly backwards.
#
# The mechanism does not transfer literally (this is a price axis, not the toward/away one), but
# the pin is deliberately blunt and reintroducing the word into the same prompt is not worth
# arguing with. `cheaper`/`pricier` is also plainly better vocabulary: "lower" is ambiguous
# between lower PRICE and lower QUALITY, and "show me lower" is not a sentence anyone means one
# way. The blunt test made the prompt clearer.
_PRICE_MOVES: frozenset[str] = frozenset({"cheaper", "pricier"})
# The spellings the first draft used, plus the obvious near-misses. Tolerated on the way IN only —
# the prompt asks for one vocabulary and this absorbs a model that reaches for a synonym, exactly
# as `_as_weighted` still maps the retired `direction` strength label rather than degrading it.
_PRICE_MOVE_ALIASES: dict[str, str] = {
    "lower": "cheaper",
    "down": "cheaper",
    "less": "cheaper",
    "cheap": "cheaper",
    "higher": "pricier",
    "up": "pricier",
    "more": "pricier",
    "nicer": "pricier",
    "pricey": "pricier",
}


def _as_price_direction(v: Any) -> list[dict[str, str]]:
    """Parse `price_direction` into `[{"move": "cheaper"|"pricier", "category": str}]`.

    Anything that is not a known move is DROPPED rather than guessed at. A misread move sends the
    user's whole feed the wrong way on price, which is worse than hearing nothing — the same
    reasoning `_as_weighted` uses for degrading an unknown strength to soft rather than to
    `eliminate`."""
    if not isinstance(v, list):
        return []
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for x in v:
        raw = (x.get("move") or x.get("direction")) if isinstance(x, dict) else x
        move = str(raw or "").strip().lower()
        move = _PRICE_MOVE_ALIASES.get(move, move)
        if move not in _PRICE_MOVES:
            continue
        category = str(x.get("category") or "").strip().lower() if isinstance(x, dict) else ""
        if category in seen:
            continue
        seen.add(category)
        out.append({"move": move, "category": category})
    return out


# A term that is a PRICE PHRASE rather than a taste. OBSERVED: "nothing over 100 dollars please"
# landed the literal string in the rejection ledger, where it enforced nothing and was read back to
# the user as a rejection he had made. Anchored on a NUMBER plus a money word, so "flashy" and
# "boring jeans" are untouched and the zero-over-reach line from Pass B holds.
_PRICE_PHRASE = re.compile(
    r"\d.*\b(?:dollars?|usd|bucks?|quid|pounds?|eur|euros?)\b|[$£€]\s*\d|\d+\s*(?:k\b)"
    r"|\b(?:over|under|below|above|max|maximum|less than|more than|cheaper than|no more than)\b[^a-z]*\d",
    re.I,
)


def _drop_price_phrases(terms: list[str]) -> list[str]:
    """Drop terms that state a PRICE rather than a taste — R5 Pass F (F2).

    DETERMINISTIC, NOT A PROMPT RULE, and the third guard of this shape after `_drop_contentless`
    and `_drop_adjacency_seeds`. The prompt is told a ceiling is not a rejection; that ask is
    unenforceable, and the cost of it failing is not a missed filter but a WRONG LEDGER — the
    activity panel reads the away bucket back to the user, so "nothing over 100 dollars" persisted
    as a standing taste rejection of a phrase, forever, enforcing nothing.

    A price phrase is not a contentless term and does not belong in `_drop_contentless`: it carries
    real meaning, it is simply meaning that belongs in the `budget` channel. Kept separate so the
    two logs say different things.
    """
    kept = [t for t in terms if not _PRICE_PHRASE.search(str(t))]
    if len(kept) != len(terms):
        logger.info(
            "mart: dropped %d price phrase(s) from the taste ledger — a ceiling is a number, not a rejection: %s",
            len(terms) - len(kept),
            [t for t in terms if t not in kept],
        )
    return kept


def _drop_adjacency_seeds(toward: list[str], adjacent: list[dict[str, str]]) -> list[str]:
    """Remove a brand from `toward` when the same message asked who ELSE makes things like it.

    DETERMINISTIC, NOT A PROMPT RULE — the same argument as `_drop_contentless`. The prompt is told
    plainly that the brand goes in `adjacent_to` and nowhere else, and that ask is unenforceable: a
    model that emits it in both lists would write a standing Filson preference off a question about
    Filson, which is the Pass C defect exactly. A guard at the boundary cannot drift with a model
    version.

    MATCHED ON THE SLUG, not the string, so "Filson" in one list and "filson" in the other still
    collapse. An off-graph brand falls back to a casefolded compare, which is the best available
    answer when `brand_slug` has nothing to say.
    """
    if not adjacent or not toward:
        return toward
    from services.fashion.brand_graph import brand_slug

    seeds = {(brand_slug(a["brand"]) or a["brand"].strip().lower()) for a in adjacent}
    kept = [t for t in toward if (brand_slug(t) or str(t).strip().lower()) not in seeds]
    if len(kept) != len(toward):
        logger.info(
            "mart: dropped %d adjacency seed(s) from toward — the ask was who else, not more: %s",
            len(toward) - len(kept),
            [t for t in toward if t not in kept],
        )
    return kept


def _as_weighted(v: Any, sign: float) -> dict[str, float]:
    """Term -> signed magnitude, for one direction bucket.

    TOLERATES A BARE STRING and falls back to DEFAULT_STRENGTH. That is not politeness to a sloppy
    model, it is the failure mode that matters: an unrecognised or missing strength must degrade to
    the SOFT tier, never to `eliminate`. Under-reacting to a strong statement is recoverable in one
    more sentence; removing a brand the user still wanted is not, and it would look to them like
    Eura silently deciding on its own.

    `eliminate` is negative-only. A model that returns it on `toward` is clamped to `direction`,
    because there is no such thing as a positive elimination and the prompt says so — but a prompt
    rule that is also enforced in code cannot be broken by one bad generation.
    """
    out: dict[str, float] = {}
    for x in v if isinstance(v, list) else []:
        term = _term_of(x)
        if not term:
            continue
        strength = str(x.get("strength") or "").strip().lower() if isinstance(x, dict) else ""
        if strength not in STRENGTH_WEIGHTS:
            strength = DEFAULT_STRENGTH
        if strength == "eliminate" and sign > 0:
            strength = "direction"
        out[term] = sign * STRENGTH_WEIGHTS[strength]
    return out


def _parse_obj(raw: str) -> Any:
    """Lenient JSON-object parse (handles ```json fences + array-wrapped). Returns the
    first object, or None."""
    s = (raw or "").strip()
    if s.startswith("```"):
        s = s.split("```", 2)[1] if s.count("```") >= 2 else s.strip("`")
        if s.lstrip().startswith("json"):
            s = s.lstrip()[4:]
    s = s.strip()
    try:
        v = json.loads(s)
    except json.JSONDecodeError:
        start, end = s.find("{"), s.rfind("}")
        if start == -1 or end <= start:
            return None
        try:
            v = json.loads(s[start : end + 1])
        except json.JSONDecodeError:
            return None
    if isinstance(v, list):
        return v[0] if v and isinstance(v[0], dict) else None
    return v


def _drop_contentless(terms: list[str]) -> list[str]:
    """Drop terms that carry no taste content at all — R5 Pass C, board id 18 Item 2.

    OBSERVED. "I've got a wedding in September, show me things for that" put `things` into Cole's
    toward ledger permanently. Not `wedding`, not `September` — the filler noun out of `show me
    things`. It then sat in the ledger as a standing direction and the reply told him it had been
    noted, which is honest about a term that should never have been taken.

    A TERM IS CONTENTLESS ONLY IF EVERY TOKEN IS ONE, and the tokens that qualify are named here
    rather than borrowed. The first cut of this reused `rejection_lexicon._canon` and asked whether
    the canonical form was empty, which looked elegant and was wrong: `_WRAPPER_LEAD` carries
    INTENSIFIERS as well as determiners, so `_canon("loud")`, `_canon("big")` and
    `_canon("excessive")` are all '' — and a user rejecting "loud" would have been deleted in
    silence. That is the worst failure this system has, and it would have shipped inside the guard
    meant to prevent a milder version of it.

    The lesson is about what `_canon` is FOR. It normalises a phrase for a LOOKUP, where stripping
    too much costs a miss and the term survives to be enforced literally. Used as an EMPTINESS
    TEST, stripping too much costs the whole term. Same function, opposite blast radius.

    So `_WRAPPER_TAIL` is reused — those are genuinely content-free nouns and it is the vocabulary
    this defect is actually about — and the leading half is authored here as determiners and
    negation ONLY. No intensifiers, ever: "loud", "big" and "excessive" are things a user can
    legitimately want less of.

        'things'  -> dropped        'loud'          -> KEPT
        'stuff'   -> dropped        'too loud'      -> KEPT
        'that'    -> dropped        'looser fits'   -> KEPT
        'some things' -> dropped    'chelsea boots' -> KEPT

    An unroutable term is a MISS and earns bucket four; a contentless one was never a term at all.
    Only one of the two is worth telling the user about, which is why this runs before the ledger
    rather than inside the reply.

    DETERMINISTIC, NOT A PROMPT RULE. The prompt could be asked to stop emitting fillers and the
    ask would be unenforceable — the same reason the closing-signal work needed a fast path rather
    than more instruction. A guard at the boundary cannot drift with a model version.

    AT THE BOUNDARY, NOT IN `_clean_term`. `_clean_term` is the choke point on the way into the
    ledger and the ledger is read back to the user in the activity panel; this is an emptiness
    test on the way OUT of the classifier, and it changes nothing about how a surviving term is
    stored. Pass B do-not-regress item 3 holds — canonicalisation stays at the lookup.
    """
    kept = [t for t in terms if not _is_contentless(str(t))]
    if len(kept) != len(terms):
        logger.info(
            "mart: dropped %d contentless term(s) from the parse: %s",
            len(terms) - len(kept),
            [t for t in terms if _is_contentless(str(t))],
        )
    return kept


# Determiners and negation. Content-free as a WHOLE TERM, which is the only way this set is used.
# Deliberately NOT `rejection_lexicon._WRAPPER_LEAD`, which also carries intensifiers (loud, big,
# excessive, overly, super) — those are strippable as a PREFIX and are real terms on their own.
_CONTENTLESS_LEAD: frozenset[str] = frozenset(
    {
        "the",
        "a",
        "an",
        "all",
        "any",
        "some",
        "that",
        "those",
        "this",
        "these",
        "no",
        "not",
        "nothing",
        "never",
        "anything",
        "it",
        "them",
        "one",
        "ones",
        "kind",
        "sort",
        "type",
        # R6 W24, riding with C3. The guard caught `things` (out of "show me things") and MISSED
        # `something` (out of "show me something for a wedding"), producing the degenerate bucket-four
        # reply "I've noted something, though that isn't something I can act on yet."
        #
        # HERE AND NOT IN `_WRAPPER_TAIL`. That set lives in `services/fashion/rejection_lexicon.py`
        # and is read by the rejection canonicaliser, so a token added there changes matching for the
        # whole fashion layer — a blast radius the mart parse does not need. The comment above this
        # frozenset already establishes that the leading half is authored locally for exactly this
        # kind of reason.
        "something",
        "everything",
    }
)


def _is_contentless(term: str) -> bool:
    """True when every token of `term` is a determiner, a negation, or a filler noun."""
    from services.fashion.rejection_lexicon import _WRAPPER_TAIL, _norm

    tokens = re.findall(r"[a-z0-9]+", _norm(term))
    if not tokens:
        return True
    return all(t in _CONTENTLESS_LEAD or t in _WRAPPER_TAIL for t in tokens)


# M1 (board id 5 decision (a), option B). THE POINTING WORDS — what separates a REFERENCE from
# filler once `_is_contentless` has said the term carries no taste content of its own.
#
# The distinction this draws did not exist before, and its absence was a measured bug. MEASURED,
# live gpt-4o-mini over 15 realistic messages: "stop showing me this brand" produced
# `away: [{"term": "this brand", "strength": "eliminate"}]` — the classifier working perfectly,
# catching the direction AND the strongest magnitude in the vocabulary — and `_drop_contentless`
# then deleted it, because "this" is a determiner and "brand" is a filler noun. Zero writes, and
# the user was told "I can't handle a request like that just yet."
#
# THE USER NAMED SOMETHING. They pointed at it instead of spelling it out, which is what a person
# does in a box that sits directly under the thing they are looking at. Deleting the pointer and
# deleting a genuine "show me things" are not the same act, and answering them the same way is
# what made a working classifier look broken.
_DEICTIC_POINTERS: frozenset[str] = frozenset({"this", "that", "these", "those", "it", "them"})

# Ordinals reach the same place by a different road: "the first one" is NOT contentless (`first`
# is in neither set), so it survived the guard and landed in bucket four — "I've noted the first
# one, though that isn't something I can act on yet." Honest, and still a dead end for a message
# that pointed at a specific card. Measured in the same sweep.
_DEICTIC_ORDINALS: frozenset[str] = frozenset({"first", "second", "third", "last", "top", "bottom", "next", "previous"})


def _is_reference(term: str) -> bool:
    """True when `term` POINTS at something in the drop rather than naming a taste.

    The test is deliberately narrow: every token must already be content-free (a determiner, a
    filler noun, or an ordinal), AND at least one of them must be a pointer or an ordinal. Both
    halves are load-bearing.

    THE FIRST HALF is what keeps a real term safe. `_CONTENTLESS_LEAD`'s own docstring records
    why: an earlier version of the emptiness test reused `rejection_lexicon._canon`, which strips
    INTENSIFIERS, so "loud", "big" and "excessive" all canonicalised to '' — and a user rejecting
    "loud" would have been deleted in silence. Requiring every token to be content-free means a
    term carrying any real word ("this loud print") is never treated as a bare pointer.

    THE SECOND HALF is what keeps filler filler. "show me things" and "show me something" must
    still be dropped without comment — nothing was named, so there is nothing to ask about. Only
    a term that actually points earns a question.

        'this brand'    -> True         'things'    -> False (filler, still dropped)
        'this vibe'     -> True         'something' -> False (filler, still dropped)
        'the first one' -> True         'loud'      -> False (a real term, always kept)
        'that stuff'    -> True         'this loud print' -> False (carries a real word)
    """
    from services.fashion.rejection_lexicon import _WRAPPER_TAIL, _norm

    tokens = re.findall(r"[a-z0-9]+", _norm(term))
    if not tokens:
        return False
    allowed = all(t in _CONTENTLESS_LEAD or t in _WRAPPER_TAIL or t in _DEICTIC_ORDINALS for t in tokens)
    return allowed and any(t in _DEICTIC_POINTERS or t in _DEICTIC_ORDINALS for t in tokens)


# What a reference was pointing AT, when the noun says so. Only used to pick which question to
# ask — a wrong guess costs a slightly-off question, never a ledger write.
_BRAND_REFERENT: frozenset[str] = frozenset({"brand", "brands", "label", "labels", "maker"})


def _reference_kind(term: str) -> str:
    """ "brand" when the reference names a brand ("this brand"), else "item"."""
    from services.fashion.rejection_lexicon import _norm

    tokens = re.findall(r"[a-z0-9]+", _norm(term))
    return "brand" if any(t in _BRAND_REFERENT for t in tokens) else "item"


def feedback_is_unactionable(fb: Feedback) -> bool:
    """True when this parse will produce a dead-end reply — bucket four or bucket five.

    PURE, AND THAT IS WHY IT EXISTS. In prod `apply_feedback` runs INSIDE `apply_mart_state`'s row
    lock, where `apply_mart_state`'s contract forbids I/O — so the acknowledgment call has to be
    made BEFORE the lock, next to the classify call that is already hoisted out. Which means
    deciding "will this dead-end?" without the ledger.

    It can be decided without one. Every structured channel is a fact about the PARSE, and whether
    a taste term reaches a target is a question for the graph (`_score_targets`) and the router
    (`route_toward_term`), neither of which reads user state. The ledger only affects HOW MUCH a
    term moves, never whether it landed anywhere — so this agrees with the reply that
    `_feedback_reply` will independently produce.
    """
    from services.mart.harness.need_generator import ROUTE_NONE, route_toward_term

    if fb.budget or fb.adjacent or fb.occasions or fb.price_direction or fb.references or fb.target_negative:
        return False
    for term in list(fb.toward) + list(fb.away):
        if _score_targets(term):
            return False
    return not any(route_toward_term(t)["kind"] != ROUTE_NONE for t in fb.toward)


# DRAFT COPY — the MECHANISM is what board id 20 asked for; the wording is Marcus's and rides the
# batched voice pass with the other draft items.
#
# THE WHOLE RISK IS THE OVER-CLAIM, and it is why this prompt spends more words forbidding things
# than asking for them. Buckets four and five exist SPECIFICALLY to avoid telling the user we took
# a direction we did not take — rulings A1 and C3 both closed exactly that — and handing a language
# model the same turn with no constraint is the fastest way to reopen it. The deterministic reply
# stays as the fallback for every failure, so the worst case is today's behaviour.
_ACK_PROMPT = (
    "A user typed this into the feedback box of a shopping feed:\n"
    '"{message}"\n\n'
    "We could not turn it into anything actionable. You are Eura, their stylist. Reply in ONE "
    "short sentence.\n\n"
    "THIS IS A NUDGE, NOT A QUESTION. The box is fire-and-forget — they cannot reply to you. Say "
    "plainly that it did not land, then show them the KIND of thing that would.\n\n"
    "HARD RULES:\n"
    "- Do NOT ask a question. They have no way to answer it.\n"
    "- Do NOT claim you will change, steer, adjust, or look for anything. You are not going to.\n"
    "- Do NOT invent a preference they did not state.\n"
    "- Do NOT apologise, and do not say you are limited or still learning.\n"
    "- Talk like a normal person. No stylised quips, no clever fragments, no taglines. If it "
    "sounds like a brand voice, rewrite it plainer.\n"
    "- USE ONLY THESE EXAMPLES, WORD FOR WORD, and pick one or two: less formal / more earthy "
    "tones / nothing over $100 / a brand you like. Do NOT invent your own examples.\n"
    "- Do NOT use quotation marks of any kind in your reply.\n"
    "- No greeting, no sign-off, no emoji.\n\n"
    "GOOD: I could not quite get that — try something more specific, like less formal or nothing "
    "over $100.\n"
    "GOOD: That one is a bit vague for me. Try naming a style, a brand you like, or a budget.\n"
    "BAD:  What part is not your style?          (a question they cannot answer)\n"
    "BAD:  Got it, I will steer away from that.  (claims a change that did not happen)\n"
    "BAD:  Noted. Nothing loud, nothing vague.   (a stylised quip, not a sentence)\n"
    "BAD:  Try something like boho chic.         (an invented example, and off-register)\n"
    "Reply with the sentence only."
)

# One sentence. Anything longer is the model explaining itself, which is the register this is
# meant to replace — and a truncated reply reads worse than the deterministic one it displaces.
_ACK_MAX_CHARS = 160


async def acknowledge(message: str, *, completer: Completer | None = None) -> str:
    """One Eura-voice sentence for a message nothing could be done with. "" on ANY failure.

    Returning "" is not a degraded path, it is the DESIGNED one: the caller keeps the ratified
    deterministic reply, so an unreachable model, an over-long answer or a refusal all land on
    exactly today's behaviour rather than on an apology about an apology."""
    fn = completer or _default_completer
    try:
        out = (await fn(_ACK_PROMPT.format(message=message[:400]))).strip()
    except Exception as e:
        logger.warning("mart: acknowledgment failed (%s); falling back to the deterministic reply", e)
        return ""
    out = out.strip().strip('"').strip()
    # An UNBALANCED DOUBLE quote ships a visibly broken sentence — measured: `try specifying a
    # style like "bohemian or a budget like "under $50.` The prompt forbids quotes; this is the
    # backstop for a model that used them anyway, and dropping the reply is right because the
    # deterministic copy underneath is never broken.
    #
    # ANY DOUBLE QUOTE, not an unbalanced one. Counting parity was my first cut and it does not
    # catch the measured failure at all: that string carried TWO quotes, both used as openers, so
    # it is even and passes. The prompt forbids quotation marks outright, so their presence is
    # already evidence the model went off-script — and the deterministic copy underneath is never
    # broken, which makes rejecting cheap.
    #
    # APOSTROPHES ARE NOT QUOTES. The parity version also counted them and threw away four of five
    # perfectly good replies, because "didn't" and "isn't" carry exactly one. An apostrophe is a
    # letter in English, not an opening delimiter waiting to be closed.
    if '"' in out:
        logger.info("mart: acknowledgment had an unbalanced quote; falling back")
        return ""
    if not out or len(out) > _ACK_MAX_CHARS:
        logger.info("mart: acknowledgment unusable (%d chars); falling back", len(out))
        return ""
    return out


# Gate 3a — the `keep` clause, and why a term inside one can never be an avoid.
#
# THE OBSERVED FAILURE. hana: "more architectural shapes and volume, keep it black" parsed to
# away={'black'}. Her typed arm then returned ZERO black-titled cards against a control of ten,
# replaced by parchment, brown, olive, ivory and grey. She asked to keep the one thing the
# system removed. marcus: "keep it rugged but considered" -> away={'rugged'} with tag:outdoor
# and tag:workwear demoted 3.0 each, which is his own declared lane. sofia: "keep the palette
# quiet" -> away={'palette'}.
#
# WHY A DETERMINISTIC REPAIR RATHER THAN A PROMPT FIX. A prompt change is the cheaper instinct
# and this file's own principle prefers it — but it cannot be tested, cannot be reverted
# independently, and would move behaviour for the flag-off path too. "keep X" meaning "preserve
# X" is a fact about English, not a judgement call, so it can be enforced rather than requested.
_KEEP_CLAUSE = re.compile(r"\bkeep(?:ing)?\s+(?:it|the|them|things|that)?\s*(.{0,60})", re.I)

# Inside a keep clause these flip the polarity back: "keep it simple, NOT fussy" leaves `fussy`
# an avoid. Without this the repair would drag genuine negatives into `toward`, which is a worse
# failure than the one it fixes because it is silent.
_KEEP_NEGATORS = re.compile(r"\b(?:not|no|never|less|without|minus|away from|nothing)\b", re.I)


def _repair_keep_polarity(message: str, toward: list[str], away: list[str]) -> tuple[list[str], list[str], list[str]]:
    """Move any away term that sits inside a `keep ...` clause over to toward.

    Returns (toward, away, moved). `moved` is returned rather than logged so the caller can put
    it on the turn — the 2026-09-04 run published a table whose evidence was a log line nobody
    read, and a silent repair is the same mistake in the other direction.

    Scoped to the clause, not the sentence. "keep it black, less streetwear" must move `black`
    and leave `streetwear` alone, so the span ends at the next clause boundary.
    """
    if not away or not message:
        return toward, away, []

    spans: list[str] = []
    for m in _KEEP_CLAUSE.finditer(message):
        span = m.group(1)
        # Cut at the next clause boundary so a following avoid is not swallowed.
        for sep in (",", ";", ".", " and ", " but not ", " except "):
            idx = span.lower().find(sep)
            if idx > 0:
                span = span[:idx]
        spans.append(span)
    if not spans:
        return toward, away, []

    moved: list[str] = []
    kept_away: list[str] = []
    for term in away:
        t = term.strip().lower()
        in_keep = False
        for span in spans:
            low = span.lower()
            pos = low.find(t)
            if pos < 0:
                continue
            # A negator BEFORE the term inside the same clause means the keep does not cover it.
            if _KEEP_NEGATORS.search(low[:pos]):
                continue
            in_keep = True
            break
        if in_keep:
            moved.append(term)
        else:
            kept_away.append(term)

    if not moved:
        return toward, away, []
    merged = list(toward) + [t for t in moved if t not in toward]
    logger.info("mart: keep-clause polarity repair moved %s from away -> toward", moved)
    return merged, kept_away, moved


async def classify_feedback(
    message: str, *, feed: dict[str, Any] | None = None, completer: Completer | None = None
) -> Feedback:
    """Parse typed feedback into taste leans. Injectable `completer` (default = the
    intent_classification model) so tests run offline. Any failure -> an empty Feedback
    (a no-op), so a bad parse never corrupts state."""
    fn = completer or _default_completer
    try:
        obj = _parse_obj(await fn(build_feedback_prompt(message, feed_brands=_feed_brands(feed))))
    except Exception as e:
        logger.warning(f"mart: feedback parse failed ({e}); no-op")
        return Feedback(raw={"error": str(e)})
    if not isinstance(obj, dict):
        return Feedback(raw={"unparsed": str(obj)[:200]})
    adjacent = _as_adjacency(obj.get("adjacent_to"))
    budget = _as_budget(obj.get("budget"))
    # M1 — SPLIT THE REFERENCES OUT FIRST, across every direction bucket, before the guards run.
    # A reference is dropped from the term lists exactly as before (it must never reach the
    # ledger), but it is now CARRIED rather than discarded, so the reply can ask which one.
    references: list[dict[str, str]] = []
    seen_refs: set[str] = set()
    for bucket in ("toward", "away", "target_negative"):
        for term in _as_list(obj.get(bucket)):
            if _is_reference(term) and term.lower() not in seen_refs:
                seen_refs.add(term.lower())
                references.append({"term": term, "kind": _reference_kind(term), "direction": bucket})
    if references:
        logger.info(
            "mart: %d unresolved reference(s) in the parse: %s", len(references), [r["term"] for r in references]
        )

    def _terms(bucket: str) -> list[str]:
        return [t for t in _as_list(obj.get(bucket)) if not _is_reference(t)]

    toward = _drop_adjacency_seeds(_drop_contentless(_terms("toward")), adjacent)
    away = _drop_price_phrases(_drop_contentless(_terms("away")))
    target_negative = _drop_price_phrases(_drop_contentless(_terms("target_negative")))
    # Gate 3a. Runs AFTER the guards so it only ever sees terms that would have reached the
    # ledger — repairing a term the guards were about to delete would be a no-op that looks
    # like a fix. `target_negative` is deliberately untouched: an explicit elimination is not
    # something a `keep` clause can produce.
    # UNCONDITIONAL (CD, board id 15). "keep it black" parsed as "remove black" is a BUG, and a
    # correction does not need an off switch.
    toward, away, polarity_moved = _repair_keep_polarity(message, toward, away)
    return Feedback(
        toward=toward,
        away=away,
        target_negative=target_negative,
        adjacent=adjacent,
        budget=budget,
        price_direction=_as_price_direction(obj.get("price_direction")),
        occasions=_as_occasions(obj.get("occasions")),
        sentiment=_as_sentiment(obj.get("sentiment")),
        references=references,
        polarity_moved=polarity_moved,
        # Parsed unconditionally, not behind the flag. With the legacy prompt every entry is a bare
        # string, so this yields the soft tier for every term — which is exactly what the flag-off
        # path wants anyway, and it means the two paths differ ONLY in what the model was asked.
        #
        # FILTERED TO THE SURVIVORS (board id 5, riding with M1). This read the RAW obj, so a term
        # the guards had just deleted still left its magnitude behind — measured: "stop showing me
        # this brand" produced an empty `away` and `weights == {"this brand": -10.0}`. Harmless
        # today only because every consumer looks a weight up BY a term in `toward`/`away`, which
        # is a guarantee about the callers rather than about the data. One filter closes it.
        weights={
            k: v
            for k, v in {**_as_weighted(obj.get("toward"), 1.0), **_as_weighted(obj.get("away"), -1.0)}.items()
            if k in set(toward) | set(away) | set(target_negative)
        },
        raw=obj,
    )


# ---------------------------------------------------------------------------
# Feed delta (the loop's core; the rendered delta VIEW is a later phase)
# ---------------------------------------------------------------------------


def _entry_key(e: dict[str, Any]) -> tuple[str, ...]:
    """R3 Pass C (C3): one shared normalizer across every identity site — see `harness/identity`.

    THE DELICATE ONE. This key drives `feed_delta`, and therefore `change_rate`, whose 1.75 default
    is locked. Re-keying the other five sites and leaving this on `.strip().lower()` would move the
    number for a reason unrelated to behaviour and quietly break comparability with every prior
    measurement. Verified over the 11-drop Richard arc: 0 of 298 titles normalize differently, so
    change_rate is unchanged on real data."""
    if e.get("type") == "look":
        return ("look", str(e.get("look_id") or e.get("name") or ""))
    return ("item", *product_identity(e))


def feed_delta(v0: dict[str, Any] | None, v1: dict[str, Any] | None) -> dict[str, Any]:
    """Pure v0 -> v1 diff over two blended feeds: kept / new / dropped / moved."""
    f0 = (v0 or {}).get("feed", []) or []
    f1 = (v1 or {}).get("feed", []) or []
    k0 = [_entry_key(e) for e in f0]
    k1 = [_entry_key(e) for e in f1]
    s0, s1 = set(k0), set(k1)
    kept = [k for k in k1 if k in s0]
    new = [k for k in k1 if k not in s0]
    dropped = [k for k in k0 if k not in s1]
    pos0 = {k: i for i, k in enumerate(k0)}
    pos1 = {k: i for i, k in enumerate(k1)}
    moved = [k for k in kept if pos0.get(k) != pos1.get(k)]
    return {
        "size_before": len(k0),
        "size_after": len(k1),
        "kept": len(kept),
        "new": len(new),
        "dropped": len(dropped),
        "moved": len(moved),
        "change_rate": round((len(new) + len(dropped)) / max(1, len(k0)), 4),
        "new_items": [list(k) for k in new],
        "dropped_items": [list(k) for k in dropped],
    }


# ---------------------------------------------------------------------------
# Utility-voice replies (deterministic templates — TEXT-ONLY, CD #200)
# ---------------------------------------------------------------------------


def _join(terms: list[str]) -> str:
    terms = [t for t in terms if t]
    if not terms:
        return ""
    if len(terms) == 1:
        return terms[0]
    return ", ".join(terms[:-1]) + " and " + terms[-1]


# R5 Pass B (B4). What a typed term actually reached, as the outcomes the reply may distinguish —
# four at Pass B, five as of R5 Pass F (F0b). MEMBERSHIP GREW, THE SHAPE DID NOT: `RES_ROUTED` is
# split out of `RES_PROMPT` on a value `_resolution` already agreed with, per the id 25 constraint.
# Written by `apply_feedback` from values it already computes; see `_resolution` below.
RES_SCORE = "score"  # a brand or tag score target — moves the rerank
RES_COLOR = "color"  # the colour channel (`preferred_colors`) — a real channel, just not the lane
RES_PROMPT = "prompt"  # carried into the generation prompt only — steers, but moves no target
RES_NONE = "none"  # nothing at all
# R5 Pass F (F0). The fifth outcome, split OUT of RES_PROMPT — a term that routed to a named
# garment slot or to a bounded set of categories. See `_resolution` for why it was invisible.
RES_ROUTED = "routed"  # routed to a slot / a bounded category set — a steer that can be NAMED


def _routed_phrase(term: str, route: dict[str, Any] | None) -> str:
    """One routed term, said the way a person would say it — R5 Pass F, board id 32 ruling 1.

    NAMES THE CATEGORY ONLY WHERE IT ADDS SOMETHING, which is a mechanism distinction rather than a
    style one. A SLOT route means the term IS the garment ("scarves" -> the scarves slot), so naming
    the slot restates the word: "scarves scarves", or worse "chelsea boots boots". A MODIFIER route
    means the term is a material and the categories are the garments it will be looked for in
    ("linen" -> shirts, trousers, knitwear) — there the category is the new information, and it is
    what Marcus's reversal at id 32 asked for.
    """
    cats = [str(c) for c in (route or {}).get("route_categories") or []]
    if (route or {}).get("route") == "modifier" and cats:
        return f"{term} {_join(cats)}"
    return term


# M1 — DRAFT COPY, PENDING VOICE SIGN-OFF, batched with the other three draft-copy items
# (5B reasoning lines, 5C accessory/camera lines, `_ADJACENCY_PHRASING`) per board id 5 (d).
# The MECHANISM is settled; the wording is Marcus's.
#
# The question names the drop's brands only when the reference was brand-shaped. For anything
# else it points at the affordance that CAN carry a reference — the card itself — because the
# feedback box has no card context and pretending otherwise is how "this brand" became a taste
# term in the first place.
# NOT A QUESTION — board id 23. The feedback box is FIRE AND FORGET: there is no reply path, so
# asking "which one do you mean?" hands the user a question they cannot answer, which is worse
# than the dead end it replaced. It has to be a REDIRECT: say what went wrong and point at the
# control that CAN carry a reference.
_REFERENCE_REDIRECT_BRAND = "I couldn't tell which brand you meant — try naming it, or tap the item directly."
_REFERENCE_REDIRECT_ITEM = "I couldn't tell which one you meant — try tapping the item directly."
# How many brands to offer before the question stops being a question. A drop carries 8-10 cards.
_REFERENCE_BRAND_CAP = 4


def _reference_question(references: list[dict[str, str]], feed_brands: list[str] | None) -> str:
    """The clarifying question for a reference that could not be resolved — M1, option B.

    ASKS RATHER THAN GUESSES. The alternative considered and rejected was resolving "this brand"
    to whichever brand the drop shows most, which invents a target the user never named — the
    board #6 P1 failure with an extra step of inference in front of it.

    One question, however many references: two pointers in one message are one confusion, and
    two questions in a row read as an interrogation."""
    if not references:
        return ""
    # The drop's brands are no longer NAMED in the copy (that was the question form), but their
    # presence still decides which redirect fits: with no brands in the drop, "try naming it" is
    # advice about a feed the user cannot see.
    names = [b for b in (feed_brands or []) if b][:_REFERENCE_BRAND_CAP]
    if any(r.get("kind") == "brand" for r in references) and names:
        return _REFERENCE_REDIRECT_BRAND
    return _REFERENCE_REDIRECT_ITEM


def _feedback_reply(
    toward: list[str],
    away: list[str],
    resolution: dict[str, str] | None = None,
    *,
    adjacency: list[dict[str, Any]] | None = None,
    budget: list[dict[str, Any]] | None = None,
    routes: dict[str, dict[str, Any]] | None = None,
    references: list[dict[str, str]] | None = None,
    feed_brands: list[str] | None = None,
    price_direction: list[dict[str, str]] | None = None,
    occasions: list[dict[str, str]] | None = None,
    sentiment: str = "",
) -> str:
    """The utility-voice acknowledgement for typed feedback.

    R5 Pass B (Problem 3, cheap half — CD board id 3 §4 as amended by board id 5 ruling A1). This
    used to be built from the classifier's terms alone, so it said "leaning more into X" whether X
    had moved anything or not. `_score` RETURNS the targets it landed on and `apply_feedback`
    discarded that return at all three call sites — the honest answer was already on the wire,
    eighteen lines above this function, and simply unread.

    WHY NOT JUST THE SCORE RETURN, which was the first ruling and was withdrawn on measurement: an
    empty `_score` return does NOT mean the term steers nothing. `elevated basics`, `running shoes`
    and `scarves` all return [] and are all `counted=True` lane signals that reach `_focus_directive`
    and the generation prompt. A reply built on the score return alone would tell those users their
    words did nothing, which is the mirror image of the over-claim it set out to fix. Both halves of
    the acceptance criterion now hold: no reply claims a steer for a term that resolved to nothing,
    and no reply denies a steer for a term that is carried.

    THE HEDGED CLAUSE CANNOT NAME WHAT THE TERM WAS, and that is a constraint rather than a
    shortcut. The only mechanism that could tell "Danner" (an off-graph brand) from "elevated
    basics" (a style phrase) at this point is the graph lookup that just returned nothing. One
    sentence has to be true of both, so it says the term was taken and will steer, and claims no
    knowledge of what kind of thing it is.

    RESOLUTION IS OPTIONAL AND DEFAULTS TO `RES_SCORE`, so every caller that does not pass it — and
    every existing test — gets the byte-identical sentence it got before.
    """
    res = resolution or {}

    def _of(kind: str, terms: list[str]) -> list[str]:
        return [t for t in terms if res.get(t, RES_SCORE) == kind]

    # R5 Pass F (F1) — THE ADJACENCY SENTENCE. It leads, because it answers a question the user
    # asked, and an answer that arrives after two taste acknowledgements reads as an afterthought.
    #
    # OBSERVED, Pass C probe on Cole: "who else makes stuff like Filson" -> "leaning into Filson",
    # unhedged, followed by a Filson cap. The reply was correct for the term as classified and
    # wrong about what the user wanted. THE CLAIM THIS SENTENCE MAKES IS DELIBERATELY NARROW: it
    # names the seed brand and says others are coming. It does NOT name the neighbours, because
    # they are a generation instruction rather than a promise — the model proposes from the
    # allowlist and search may still return nothing for one of them, and a reply that lists four
    # brands the drop then fails to contain is the over-claim of Pass B in a new place.
    #
    # DRAFT COPY, PENDING VOICE SIGN-OFF, on the bucket-four precedent.
    adjacency_bits: list[str] = []
    for ask in adjacency or []:
        brand = str(ask.get("brand") or "").strip()
        if not brand:
            continue
        if ask.get("neighbours"):
            # R5 Pass F (F4) — the hedge is selected by PROVENANCE, not by edge. Both tables carry
            # the same three edges; which table is read depends on whether the relationship being
            # claimed was authored by a human or inferred from a merchant's shelf this turn.
            # An unstamped row is graph-authored (every row written before F4), so the default
            # keeps pre-F4 replies byte-identical.
            table = _ADJACENCY_PHRASING_CATALOG if ask.get("source") == "catalog" else _ADJACENCY_PHRASING
            adjacency_bits.append(table[ask.get("edge", _DEFAULT_EDGE)].format(brand=brand))
        else:
            # THE HONEST MISS ON THIS CHANNEL, and it needs its own sentence for the same reason
            # bucket four does: a bare acknowledgment over a question the user asked reads as an
            # answer. The seed is off-graph or has no authored edges of that type, and either way
            # there is nothing to show — saying so is the only truthful option.
            adjacency_bits.append(f"I don't know {brand} well enough yet to say who's near it")

    # R5 Pass F (F2) — THE STATED CEILING, named as a constraint rather than echoed as a
    # rejection. OBSERVED, Pass C probe on Cole: "nothing over 100 dollars please" produced a
    # reply acknowledging a taste rejection of that phrase, and items over 100 kept serving. The
    # sentence has to say the NUMBER, because a number is the thing the user can check us on.
    #
    # DRAFT COPY, PENDING VOICE SIGN-OFF, on the bucket-four precedent.
    budget_bits: list[str] = []
    for b in budget or []:
        cap = b.get("ceiling")
        if not cap:
            continue
        amount = f"${cap:,.0f}" if float(cap) == int(cap) else f"${cap:,.2f}"
        budget_bits.append(f"keeping {b.get('category') or 'everything'} under {amount}")
    # The unnumbered nudge. It CANNOT say a number, and must not invent one — the resolved band it
    # moves is per-category and is not known here, so a sentence quoting a figure would be quoting
    # something the user never said and we cannot yet check. DRAFT COPY, on the bucket-four
    # precedent, batched with the other pending items.
    for d in price_direction or []:
        what = d.get("category") or "things"
        # "stepping things up a bit" was an AI quip (board id 23). Plain is better, and it also
        # says what will actually happen — the ceiling goes UP, which is a price statement, not a
        # vibe. The `cheaper` half was already plain and is unchanged.
        budget_bits.append(
            f"finding cheaper {what}" if d.get("move") == "cheaper" else f"finding more expensive {what}"
        )

    # The events. Their own sentence rather than a `bits` entry, because "Got it — leaning more
    # into X and a wedding" reads as a taste. DRAFT COPY, on the bucket-four precedent.
    #
    # SAYS THE OCCASION BACK, INCLUDING THE DATE IF THEY GAVE ONE. That is the whole correction
    # loop for this channel: "for the September wedding" is checkable, and a user who meant a
    # different September, or a different wedding, can say so.
    occasion_bits: list[str] = []
    for o in occasions or []:
        name = str(o.get("occasion") or "").strip()
        if not name:
            continue
        when = str(o.get("when") or "").strip()
        occasion_bits.append(f"the {name} {'' if not when else 'in ' + when}".strip())

    # TOWARD LEADS (board id 23). Order inside this list is the order of the sentence, and the
    # measured failure was a reading one: "more earthy tones, less preppy" produced "Got it —
    # dialing back the preppy. Earthy tones noted as a colour to lean on." The away led because the
    # colour was not in `bits` at all — it went to `tail`, which renders after the lead AND after
    # the budget line, stranding the thing the user asked FOR in a trailing status report.
    #
    # A COLOUR IS A TOWARD. It belongs here, with the other towards, ahead of the aways.
    bits = []
    if colors := _of(RES_COLOR, toward):
        # KEEPS THE RATIFIED PHRASE, just in the leading position. My first cut said "leaning into
        # navy", which reads as the RES_SCORE lane claim ("leaning more into X") and collapses a
        # distinction `test_a_colour_is_neither_claimed_as_a_lane_nor_called_a_miss` exists to
        # protect: a colour is neither a lane nor a miss, it is its own channel
        # (`preferred_colors`, read by `_color_guidance`). The wording says so; the position is
        # what board id 23 asked to change.
        bits.append(f"noting {_join(colors)} as a colour to lean on")
    if firm_toward := _of(RES_SCORE, toward):
        bits.append(f"leaning more into {_join(firm_toward)}")
    if firm_away := _of(RES_SCORE, away):
        bits.append(f"dialing back the {_join(firm_away)}")

    tail = []
    # BUCKET FIVE — THE ROUTED STEER (R5 Pass F, F0b). The mirror of the Pass B over-claim, and the
    # last population in this function that was being described wrongly.
    #
    # OBSERVED, Pass C: `scarves` routed to the scarves slot, a scarf was served on three
    # consecutive drops, and the reply said the lane could not be pinned down. The hedge below is
    # honest about a term that reached only the prompt's raw string; said over a term that named a
    # SLOT it is an under-claim, and the user cannot tell the two apart. Pass B fixed the reply
    # claiming a steer it did not have; this is the same defect arriving from the other side.
    #
    # DRAFT COPY — PENDING VOICE SIGN-OFF. Shipped as draft deliberately, on the precedent of
    # bucket four below, which shipped as draft, was measured across the Richard arc, and was
    # ratified afterward. The sentence claims the steer and stops there.
    #
    # WHAT IT DELIBERATELY DOES NOT DO IS NAME THE CATEGORY. `route_categories` is in hand here and
    # the mechanism could say "I'll look for scarves in knitwear" — but that would be the first
    # time this surface names a garment category back to the user conversationally, and that is a
    # VOICE decision rather than a consequence of this bucket existing. It is Marcus's to make
    # separately. Note also that a slot route often echoes the term itself (`scarves` -> scarves),
    # so naming the category needs a rule for when it adds anything at all.
    # ONE "too" PER REPLY (id 32 ruling 1). "too" marks a clause as an addition to something firmer
    # that preceded it. Said twice in one message it stops marking anything and starts sounding like
    # a system enumerating its own state, which is exactly the tone Marcus flagged on the compound
    # cases. The FIRST clause that follows something firmer earns it; later ones do not.
    said_too = False
    if routed := _of(RES_ROUTED, toward):
        named = _join([_routed_phrase(t, (routes or {}).get(t)) for t in routed])
        said_too = bool(bits)
        tail.append(f"I'll find some {named}{' too' if bits else ''}.")

    # ONE SENTENCE, BUT THE DIRECTION IS KEPT. A user who said "more X, less Y" where neither
    # resolves should get one honest sentence rather than two identical-sounding hedges — but the
    # two halves must not be merged into a single list, because the away half includes rejections.
    # "I'll steer with shirts" for a term the user REJECTED reads as a promise to show more of it,
    # which is the same over-claim in a new place.
    carried_to, carried_away = _of(RES_PROMPT, toward), _of(RES_PROMPT, away)
    if carried_to or carried_away:
        # EACH HALF CARRIES ITS OWN VERB (id 32 ruling 1). The old shape was "I'll steer {toward X /
        # away from Y}", one verb governing two prepositional phrases — which is why dropping `steer`
        # broke the grammar rather than just the register. A human says what they will do to each
        # side, so each half is now a clause instead of a phrase.
        halves = []
        if carried_to:
            halves.append(f"keep an eye out for {_join(carried_to)}")
        if carried_away:
            halves.append(f"ease off {_join(carried_away)}")
        # "too" only when something firmer preceded it, or the sentence reads as a correction to
        # nothing. Same reason the lead-in below drops ", noted." once a tail exists: "Got it,
        # noted." is the reply for a message that produced NO signal at all, and it stops being
        # true the moment there is something to report.
        # `routed` counts as something firmer for the same reason `bits` does — it is an unhedged
        # claim, so a hedge following it is a correction to something.
        also = " too" if (bits or routed) and not said_too else ""
        plural = "those aren't things" if len(carried_to) + len(carried_away) > 1 else "that's not something"
        tail.append(f"I'll {_join(halves)}{also}, though {plural} I can pin to a category yet.")

    # BUCKET FOUR — THE HONEST MISS, and it needs its own sentence as of R5 Pass C §22b.
    #
    # `RES_NONE` used to be nearly unreachable: every counted-but-unresolved toward term took
    # `RES_PROMPT`, because it genuinely did reach the generation prompt through `lane_terms`' raw
    # string. §22b closes that channel for a term that routes nowhere, which moves a real population
    # into this bucket — and its only rendering was "Got it, noted.", copy authored for a message
    # carrying NO TERMS AT ALL.
    #
    # A bare acknowledgment for a term the user actually named reads as confirmation. That is
    # exactly the over-claim ruling A1 exists to close, arriving from the other direction: bucket
    # four is the honest MISS, so it has to name what missed. Measured against the shipped tests,
    # `Danner` gets a hedge today and would have silently become "Got it, noted."
    #
    # It cannot say WHAT the term was, for the same reason the hedge above cannot: an off-graph
    # brand and an unresolved style phrase are indistinguishable here — the lookup that could have
    # told them apart is the one that just returned nothing.
    #
    # THE TERM IS CARRIED VERBATIM, MID-SENTENCE. The colour bucket above capitalises its term
    # because it leads the sentence; doing that here would re-case the user's own words, and
    # `test_the_hedge_does_not_claim_to_know_what_the_term_was` compares the two hedges by
    # substituting the term — a sentence that title-cases "elevated basics" and not "Danner" fails
    # that comparison for a reason that is real: it is treating them as different kinds of thing.
    #
    # RATIFIED 2026-08-10. Shipped as draft and measured before it was signed off: four unresolved
    # toward terms across the Richard validation arc, every one of them given this bucket, and zero
    # false steer claims in the arc (against R4's 5 of 6 probes claiming a steer for a term that
    # resolved to nothing). CD's read at board id 18 was that it is a wording call rather than a
    # mechanism call, and the wording stands.
    if missed := _of(RES_NONE, toward):
        verb = "aren't" if len(missed) > 1 else "isn't"
        tail.append(f"I've noted {_join(missed)}, though that {verb} something I can act on yet.")

    if bits:
        lead = f"Got it — {_join(bits)}."
    else:
        # An adjacency ask alone is not a "noted" — it is a question being answered, so the bare
        # acknowledgment would be as wrong here as it is over a bucket-four term.
        #
        # BUCKET FIVE — THE ZERO-WRITE CASE (R6 C3, copy authored by Marcus, board id 5).
        #
        # OBSERVED, Set 2 wedding probe: "I've got a wedding in September, show me things for that"
        # produced an empty toward, no occasion mechanism exists, the feed was unchanged in register
        # — and the reply was "Got it, noted." The drop that followed contained a flannel plaid
        # shirt, a wax bucket hat and two blank crewnecks. Better than R4 (which falsely claimed a
        # steer) and worse than an honest decline.
        #
        # THIS BRANCH WAS ALREADY CORRECTLY TARGETED. It is reached only when `bits`, `tail`,
        # `adjacency_bits` and `budget_bits` are ALL empty — which is exactly "nothing was written
        # to state". The bucket existed; the sentence was wrong. So C3 is a change to one string
        # and not a restructure, and bucket membership is extended rather than rebuilt.
        #
        # NO "GOT IT" PREFIX, and that is the whole ruling. The other four buckets lead with "Got
        # it" because they CONFIRM ACCEPTANCE. This bucket is the opposite: it has to say that
        # nothing was taken. A "Got it" here would reproduce the exact over-claim C3 exists to
        # close, in the one place where the system knows for certain it did nothing.
        #
        # Distinct from bucket four, which is the honest MISS — a term the user named that reached
        # no channel. That has its own ratified copy above and the two are disjoint by construction:
        # bucket four requires a term, this branch requires none.
        # M1 — A REFERENCE IS NOT A ZERO-WRITE. Bucket five's copy exists to say that NOTHING was
        # taken, and it is right whenever that is true. It stopped being true for a pointed
        # message: the user named something, we simply could not tell which one, and the answer to
        # "which one" is a question rather than an apology. Measured over 15 realistic messages,
        # 3 of the 6 bucket-five cases were pointers.
        # A VERDICT WITH NO TERMS IS STILL SOMETHING WE ACT ON, so it is not the zero-write case.
        # Plain copy, per Wahab's pass — this says what will happen and nothing else. DRAFT.
        if not (tail or adjacency_bits or budget_bits or occasion_bits) and sentiment:
            return (
                "Got it, I'll switch things up."
                if sentiment == "negative"
                else "Good to know — I'll keep this direction."
            )
        if not (tail or adjacency_bits or budget_bits or occasion_bits) and (
            question := _reference_question(references or [], feed_brands)
        ):
            return question
        lead = (
            "Got it."
            if (tail or adjacency_bits or budget_bits or occasion_bits)
            else "I can't handle a request like that just yet."
        )
    return " ".join(
        [
            lead,
            *([f"{_join(adjacency_bits)}."] if adjacency_bits else []),
            *([f"{_join(budget_bits)[:1].upper()}{_join(budget_bits)[1:]}."] if budget_bits else []),
            # AFTER the budget line and BEFORE the hedges: an event is the most concrete thing in
            # any of these sentences, and burying it under "though that's not something I can pin
            # to a category yet" would read as though the wedding were the part we could not act on.
            *([f"I'll pull some things together for {_join(occasion_bits)}."] if occasion_bits else []),
            *tail,
        ]
    )


# ---------------------------------------------------------------------------
# The Mart object — the shared surface contract (harness + app)
# ---------------------------------------------------------------------------


def _dedup(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for it in items:
        key = it.strip().lower()
        if it.strip() and key not in seen:
            seen.add(key)
            out.append(it.strip())
    return out


# Board #6 P1. A raw card ref used to reach the ledger verbatim — HTML entity, truncation and
# all — because an unresolvable ref is echoed straight into `terms`. A2.4 stops that at the
# source; this is the belt-and-braces guard, and it is correct under EVERY ruling on P1, which
# is why it lands first.
#
# The bound is 80, deliberately NOT a round 40. Scanning the sim logs for over-long ledger keys
# turned up 27 hits that were all ONE legitimate string — the look palette 'earthy / muted /
# warm — rust, faded olive, ecru, amber', 54 chars. A tighter bound would silently mangle real
# taste terms, which is a worse failure than the pollution it prevents: a truncated palette is
# still a plausible-looking key, so nothing would ever look wrong.
TERM_MAX_LEN = 80


def _match_key(s: Any) -> str:
    """Normalize a string for CARD MATCHING — board #12, the entity-decode defect.

    Applied to BOTH the incoming ref and every feed field it is compared against. Decoding only
    the incoming ref (the obvious one-liner) fixes encoded-ref vs clean-title and leaves
    clean-ref vs ENCODED-TITLE broken — and the feed pipeline demonstrably emits entity-encoded
    titles, which is where the Phase 1 contamination string came from. In an app the client
    sends back what it was rendered, so which side carries the encoding is arbitrary. Normalizing
    both closes all four combinations for the same cost.

    DELIBERATELY NOT `_clean_term`, and the two must not be merged. `_clean_term` truncates at
    TERM_MAX_LEN because it protects the LEDGER. A match key must NEVER truncate: two long titles
    sharing an 80-char prefix would collapse to one key and re-introduce the P2 mis-target class
    through the back door — the exact bug this resolver was rewritten to kill.

    R3 Pass C (C3): the normalization itself now lives in `harness/identity.normalize_key`, which
    the six identity sites also use — so the key that FINDS a card and the key that PINS it are the
    same transform by construction rather than by two copies staying in sync."""
    return normalize_key(s)


def _clean_term(term: Any) -> str:
    """Normalize one value on its way into `toward` / `away` / `interest` / `hard_rejections`.

    Decodes HTML entities, collapses whitespace, and bounds the length. Returns "" for anything
    that survives as empty — callers must skip those rather than store a blank key.

    `unescape` runs BEFORE the bound so the length is measured on what the term actually reads
    as, not on its encoded form ('&#39;' is 5 chars encoding 1).

    R3 Pass C (C3): shares `identity.collapse` with `_match_key` and stops there. Two differences
    from an identity key, both deliberate: it TRUNCATES at TERM_MAX_LEN (it protects the ledger, not
    a lookup) and it PRESERVES CASE (a ledger term is read back to the user — lowercasing would put
    "nike" in the activity panel)."""
    return collapse(term)[:TERM_MAX_LEN].strip()


def _fold_key(term: str) -> str:
    """The SPELLING-INSENSITIVE identity of a ledger term — R4 Pass A (Problem 13).

    Anonymousism logged as `anonymousism` at wk4/7/9 and as `anonymous ism` at wk5/10 (via redcast
    heritage co.), so one brand held two ledger buckets and each accumulated on its own. Neither
    reached PROMOTE_THRESHOLD when together they would have — a signal silently halved by a
    merchant's spacing.

    Removes non-alphanumerics AND strips accents. Both halves are load-bearing on real data:
    spacing gives `anonymous ism`/`anonymousism`, and accents give `Aimé Leon Dore`/`Aime Leon
    Dore` — both spellings of ALD are in the reports on disk, and without the accent fold they
    would stay two buckets in exactly the way this exists to stop.

    Distinct terms stay distinct ("muted earthy tones" folds to `mutedearthytones`, not to any
    other lane); the merges it creates are the real ones — `red wing`/`redwing`, `A.P.C.`/`APC`.

    Deliberately NOT `identity.normalize_key`: that one is load-bearing for `_entry_key` and
    therefore for change_rate 1.75, and the identity module's own docstring warns that re-keying it
    moves the number for reasons unrelated to behaviour. This folds a LEDGER key only.
    """
    flat = unicodedata.normalize("NFKD", term.lower())
    return re.sub(r"[^a-z0-9]+", "", "".join(c for c in flat if not unicodedata.combining(c)))


def _merge_spelling(bucket: dict[str, int], term: str) -> str:
    """Return the key `term` should be counted under: an existing bucket entry that folds the same,
    else `term` itself. FIRST SPELLING SEEN WINS THE LABEL — the ledger term is read back to the
    user in the activity panel, so the fix must unify the COUNT without rewriting the display into
    a mangled fold ("Aimé Leon Dore" must never render as `aimleondore`)."""
    if term in bucket:
        return term
    fold = _fold_key(term)
    if not fold:
        # A term with no alphanumerics at all folds to "" — and so does every OTHER such term, so
        # merging on it would collapse unrelated entries into one bucket. Rare, but the whole point
        # of this function is that a merge is only ever between two spellings of one thing.
        return term
    for existing in bucket:
        if _fold_key(existing) == fold:
            return existing
    return term


def _clean_bucket(raw: Any) -> dict[str, int]:
    """Sanitize a counted ledger bucket coming back from persistence (board #6 P1, A2.2).

    Two keys can normalize to the SAME clean key (an escaped and an unescaped copy of one term),
    so counts are SUMMED rather than last-write-wins — dropping one would quietly lower a term
    that had already earned its weight, and summing is the only merge that preserves the
    'repeated signals compound' contract PROMOTE_THRESHOLD depends on."""
    out: dict[str, int] = {}
    for k, v in (raw or {}).items():
        t = _clean_term(k)
        if not t:
            continue
        try:
            n = int(v)
        except (TypeError, ValueError):
            n = 1
        # R4 Pass A (Problem 13): the same merge `_bump` does, applied on the way back IN, so a
        # state persisted BEFORE the fix — already carrying both spellings as separate buckets —
        # collapses on first hydration instead of staying split forever.
        t = _merge_spelling(out, t)
        out[t] = out.get(t, 0) + n
    return out


def _utc_now_iso() -> str:
    """Timestamp for a score write — the decay input (Step 5). UTC and ISO-8601 so it round-trips
    through JSONB and sorts lexicographically, which is what `_clean_scores` relies on to keep the
    latest of two colliding timestamps."""
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


# R3 Pass E §3, Step 5 — DECAY. Scores fade toward zero when no new signal arrives on that target.
# "Halve every 8 weeks of inactivity" (CD), so this is a true exponential half-life rather than the
# linear-per-day curve `closet/confidence.decay` uses. The SHAPE is copied from there deliberately:
# a pure function applied at READ time, never a destructive mutation on a schedule. There is no
# background job infrastructure, and mutating on rebuild would compound — two rebuilds in one
# session would decay twice for zero elapsed time.
SCORE_HALF_LIFE_DAYS = 56.0

# Below this magnitude a decayed score is treated as gone, so a target that has faded to noise stops
# appearing in the ledger's effective read at all. Without a cutoff a score asymptotes toward zero
# forever and a six-month-old tap keeps a brand fractionally tilted for the life of the account.
SCORE_EPSILON = 0.25


# R5 Pass E (Marcus, board id 59) — THE CHANNELS THAT DO NOT FADE.
#
# "Tag scores decaying makes sense — less rugged is a taste direction that evolves. But 'I don't
# like Uniqlo' is a brand preference and those are durable." Under the 56-day half-life a -10 decays
# past the -8 drop threshold in about 18 days: the user rejects a brand four times and it is back in
# three weeks, which would feel broken.
#
# THE MODEL: accumulated brand removal is permanent until the user explicitly reverses it. They
# disliked their way out, they can talk their way back in. A real stylist stops bringing you Uniqlo
# after four rejections and does not start again on her own three months later.
#
# WHAT THIS COSTS, recorded because it is now the ONLY reversal path and was previously one of two.
# A brand at -10 climbs +1.0 per card like and ships again above -8, so three likes — symmetrical in
# COUNT with the three dislikes that removed it, and asymmetrical in WEIGHT (2.7 each down, 1.0 each
# up). A spoken positive clears it in one. That asymmetry is deliberate (a user saying "I want Uniqlo
# back" is a stronger signal than a tap) and is said out loud here so a future pass does not read the
# three-and-three as designed symmetry. Ratified at board id 66, ruling 2b.
_DECAY_EXEMPT_KINDS: frozenset[str] = frozenset({"brand"})


def decay_score(entry: Any, *, now: Any = None, kind: str | None = None) -> float:
    """A score entry's EFFECTIVE value: its stored magnitude, faded by time since the last signal.

    Pure and deterministic given (entry, now). Returns 0.0 for a missing entry, a missing timestamp
    (a migrated legacy signal — never stamped, so nothing to measure elapsed time from, and it reads
    UNDECAYED exactly as `closet/confidence.decay` treats a NULL `last_referenced_at`), or a decayed
    magnitude below SCORE_EPSILON.

    Clock skew is clamped to zero elapsed rather than allowed to AMPLIFY a score, which is what a
    negative elapsed time would do through the exponential.
    """
    if not isinstance(entry, dict):
        return 0.0
    try:
        score = float(entry.get("score") or 0.0)
    except (TypeError, ValueError):
        return 0.0
    if not score:
        return 0.0
    # R5 Pass E — the per-channel permanence split. Returns BEFORE the timestamp is consulted, so a
    # brand score is the value the ledger stores no matter how old its stamp is.
    #
    # THE EPSILON CUTOFF STILL APPLIES (Marcus, board id 66 ruling 2c): decay being off does not
    # take the noise floor off with it. Without this a -0.2 brand score — the residue of two likes
    # against a dislike — would persist for the life of the account, and the bucket would only ever
    # grow. The cutoff lived inside the decay path by accident of where it was written, not because
    # it is about decay.
    if kind in _DECAY_EXEMPT_KINDS:
        return 0.0 if abs(score) < SCORE_EPSILON else score
    ts = entry.get("ts")
    # R5 Pass E (E1) — AN EXPLICIT `now` OVERRIDES THE DETERMINISM SWITCH, and the switch's own
    # docstring is the argument for it. `EURA_MART_DISABLE_SCORE_DECAY` exists because "read-time
    # decay makes feed output a function of the WALL CLOCK", which is unreproducible in a
    # 5-runs-averaged protocol. An injected `now` removes the wall clock from the equation — the
    # same simulated instant yields the same number on every run, forever — so the reason the switch
    # exists does not apply to a caller that supplied one.
    #
    # Without this the seam is inert where it matters most: the flag is set in the working `.env`
    # (line 70), so a replay would thread a clock through four layers and still read undecayed
    # scores, which is precisely the confidently-wrong-with-no-tell failure E1 is meant to remove.
    # A caller that passes no `now` is unaffected and the switch keeps its full force there.
    if not ts or (now is None and _decay_disabled()):
        return score
    days = _days_since(ts, now=now)
    if days is None:
        return score
    faded = score * (0.5 ** (days / SCORE_HALF_LIFE_DAYS))
    return 0.0 if abs(faded) < SCORE_EPSILON else round(faded, 4)


def _decay_disabled() -> bool:
    """Determinism switch, same precedent and same reason as `reasoner`'s OFFLINE_DISABLE_DECAY.

    Validation is 5-runs-averaged. Read-time decay makes feed output a function of the wall clock,
    so two runs minutes apart would differ by a hair and a comparison arm run tomorrow would differ
    by more — which is unreproducible in exactly the metric the protocol averages to stabilise."""
    import utils.config as config

    return bool(getattr(config, "EURA_MART_DISABLE_SCORE_DECAY", False))


def _days_since(ts: Any, *, now: Any = None) -> float | None:
    """Days elapsed since an ISO-8601 stamp, or None if it cannot be read. Never raises into a sort
    key: an unparseable timestamp means "do not decay", never "drop the signal"."""
    from datetime import datetime, timezone

    try:
        then = datetime.fromisoformat(str(ts))
    except (TypeError, ValueError):
        return None
    if then.tzinfo is None:
        then = then.replace(tzinfo=timezone.utc)
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return max(0.0, (current - then).total_seconds() / 86400.0)


def _latest_ts(a: Any, b: Any) -> Any:
    """The later of two ISO-8601 stamps, comparing INSTANTS rather than strings.

    A lexicographic compare is right only while every writer emits the same UTC offset, and this
    runs inside `_clean_scores`, an external-input boundary hydrating a DB blob. Two stamps for the
    same instant written at different offsets ("...T00:00:00+00:00" and "...T20:00:00-05:00") sort
    in the wrong order as strings, and the loser's timestamp becomes the decay clock — a stale one,
    so the score fades faster than the user's last signal warrants. Falls back to whichever value
    parses when the other does not."""
    from datetime import datetime, timezone

    def _dt(v: Any):
        try:
            d = datetime.fromisoformat(str(v))
        except (TypeError, ValueError):
            return None
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)

    da, db = _dt(a), _dt(b)
    if da is None and db is None:
        # Neither is a usable instant. Return None rather than passing the garbage through: this
        # value is PERSISTED, and a null already means "undecayed" unambiguously, where a stored
        # "not-a-date" means the same thing only by accident of `_days_since` failing to parse it.
        return None
    if da is None:
        return b
    if db is None:
        return a
    return b if db > da else a


def _clean_scores(raw: Any) -> dict[str, dict[str, Any]]:
    """Sanitize a CONTINUOUS score bucket coming back from persistence.

    Sibling of `_clean_bucket`, and separate from it for one reason that would otherwise bite
    silently: `_clean_bucket` coerces with `int(v)`, so a float score round-tripping through it
    would be TRUNCATED — -0.5 to 0, and a passive-interest signal would vanish on the first
    reload while looking like it was never written.

    Keys are NOT `_clean_term`'d: a score key is a resolved brand slug or a graph taste tag, both
    already canonical and both lowercase by construction. Running the display normalizer over them
    would preserve case and re-open the write/read mismatch this model exists to close.

    Colliding keys SUM their scores (same argument as `_clean_bucket`), and keep the LATEST
    timestamp, because the timestamp drives decay and the freshest signal is the one that should
    reset it. Scores are floored on read as well as on write — `load_state` is an external-input
    boundary and must defend itself regardless of what wrote the row.
    """
    out: dict[str, dict[str, Any]] = {}
    for k, v in (raw or {}).items():
        key = str(k or "").strip().lower()
        if not key:
            continue
        if isinstance(v, dict):
            raw_score, ts = v.get("score"), v.get("ts")
        else:  # a bare number — tolerate it rather than drop a real signal
            raw_score, ts = v, None
        try:
            score = float(raw_score)
        except (TypeError, ValueError):
            continue
        if score != score or score in (float("inf"), float("-inf")):  # NaN / inf
            continue
        prev = out.get(key)
        total = (prev["score"] if prev else 0.0) + score
        keep_ts = _latest_ts(prev.get("ts") if prev else None, ts)
        out[key] = {"score": max(SCORE_FLOOR, round(total, 4)), "ts": str(keep_ts) if keep_ts else None}
    return out


def _score_targets(term: Any, *, brand_only: bool = False) -> list[tuple[str, str]]:
    """Route one ledger term to the score channel(s) it belongs in: [(kind, key), ...].

    Three outcomes, in priority order:
      brand -> [("brand", slug)]    the term names a graph brand
      tag   -> [("tag", t), ...]    the term resolves to graph taste directions (possibly SEVERAL —
                                    "rugged workwear" is {outdoor, workwear}, and a lane signal is
                                    meant to reach every brand in the lane)
      text  -> []                   neither. The caller keeps it in the legacy text bucket, which
                                    still feeds the need-gen prompt — the one channel that works on
                                    raw language and the reason an unroutable term is not a loss.

    Brand is checked FIRST because the two vocabularies overlap: a brand whose name contains a tag
    word would otherwise be read as a lane. There is no brand in the graph today for which this
    fires, but the ordering is the invariant, not the current data.

    `brand_only` REFUSES THE TAG FALLTHROUGH, and exists because that last sentence was wrong about
    where the risk lives (CD board id 28). The overlap that bites is not a GRAPH brand containing a
    tag word — it is an OFF-GRAPH one, because `_parse_taste` matches by substring rather than by
    word boundary. `brand_slug("Magellan Outdoors")` is "", so the term fell through and
    `_parse_taste` matched `outdoor` inside "Outdoors": one card tap moved a whole lane, on the
    strength of how a merchant spells its name. Measured on Marcus's arc; `Outdoor Voices` and
    `Outdoor Research` resolve identically, and any brand with `classic` or `prep` in its name does
    the same. Wrong scores that persist, compound, and are invisible to the user.

    Pass it wherever the term IS a card's brand. Do NOT pass it where the term is a lane: a look
    reacts as a UNIT and its `taste_lane` is *meant* to resolve to graph tags (CD #200), and typed
    feedback resolving through `_parse_taste` is correct and untouched by this. Opt-in for exactly
    that reason — the default has to stay the lane-resolving one.
    """
    from services.fashion.brand_graph import brand_slug
    from services.mart.harness.brand_gate import _parse_taste

    t = _clean_term(term)
    if not t:
        return []
    slug = brand_slug(t)
    if slug:
        return [("brand", slug)]
    if brand_only:
        return []
    tags = _parse_taste(t)
    if tags:
        return [("tag", str(x)) for x in sorted(tags)]
    return []


def _cat_targets(term: Any) -> list[tuple[str, str]]:
    """Route a GARMENT CATEGORY term to the `cat` channel: [("cat", canonical)] or [].

    R4 Pass D (D1). The counterpart to `_score_targets`, kept as a separate function for the reason
    that function's own docstring gives about vocabularies that overlap: the taste router matches by
    SUBSTRING, so a shared entry point would let any term containing a category word write a
    category. This one resolves through `brand_graph_schema.canonical_category` and nothing else.

    Resolving to the GRAPH's vocabulary rather than the generator's is what makes the write and the
    read speak the same language: `brand_gate` filters its pool on canonical categories, so a need
    labelled `sweatpants` and a graph shelf labelled `joggers` have to become one key here or the
    affinity would never meet the brands it is meant to rank. MEASURED: 14 of the 15 terms in
    `need_generator._CATEGORY_TERMS` map; `watches` alone has no canonical form and returns [].
    """
    from services.fashion.brand_graph_schema import canonical_category

    t = _clean_term(term)
    if not t:
        return []
    canon = canonical_category(t)
    return [("cat", canon)] if canon else []


def _clean_terms(raw: Any) -> list[str]:
    """Sanitize a list-shaped ledger (hard_rejections), preserving order and de-duping."""
    out: list[str] = []
    seen: set[str] = set()
    for x in raw or []:
        t = _clean_term(x)
        if t and t.lower() not in seen:
            seen.add(t.lower())
            out.append(t)
    return out


def _clean_adjacency_asks(raw: Any) -> list[dict[str, Any]]:
    """Sanitize the adjacency bucket coming back from persistence (R5 Pass F, F1).

    Sibling of `_clean_terms`, and an external-input boundary for the same reason `load_state`'s
    comment gives: prod hands this a DB blob, so it defends itself regardless of what wrote the row.
    A row missing its brand, or carrying an edge this build does not know, is dropped rather than
    coerced — an ask whose edge cannot be read is a question we can no longer answer, and guessing
    `lateral` for it would silently answer a different one.
    """
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for x in raw or []:
        if not isinstance(x, dict):
            continue
        brand = _clean_term(x.get("brand"))
        edge = str(x.get("edge") or "").strip().lower()
        if not brand or edge not in _ADJACENCY_EDGES:
            continue
        key = f"{brand.lower()}|{edge}"
        if key in seen:
            continue
        seen.add(key)
        row: dict[str, Any] = {
            "brand": brand,
            "edge": edge,
            "neighbours": _clean_terms(x.get("neighbours")),
        }
        # R5 Pass F (F4) — the provenance survives a round-trip through persistence, but only if it
        # was there to begin with. PRESENT-ONLY, matching `_record_adjacency_resolution`'s rule and
        # F0a's `route`: a row written before F4 carries no source, and defaulting it to "graph"
        # here would make an old blob claim a distinction that build never measured. An unknown
        # value is dropped rather than kept — this is an external-input boundary, and a source the
        # reply cannot phrase is worse than no source at all (it would pick the unhedged copy).
        source = str(x.get("source") or "").strip().lower()
        if source in _ADJACENCY_SOURCES:
            row["source"] = source
        # R5 Pass F (F4, board id 66) — the resolution reason and its timing survive persistence,
        # PRESENT-ONLY like `source`. Without this the report reads the reason on the drop the ask
        # was made and loses it on every drop after, while the ask itself persists and keeps
        # rendering — so the line would degrade back to the single string CD could not read.
        reason = str(x.get("reason") or "").strip()
        if reason:
            row["reason"] = reason
        try:
            latency = x.get("latency_ms")
            if latency is not None and not isinstance(latency, bool):
                row["latency_ms"] = float(latency)
        except (TypeError, ValueError):
            pass  # an unreadable timing is dropped, never coerced — same rule as `_clean_ceilings`
        out.append(row)
    return out


def _clean_ceilings(raw: Any) -> dict[str, float]:
    """Sanitize the budget bucket coming back from persistence (R5 Pass F, F2).

    Sibling of `_clean_adjacency_asks`, and an external-input boundary for the same reason. A
    non-numeric or non-positive ceiling is DROPPED rather than coerced: a ceiling that cannot be
    compared to a price filters nothing while making the report state a cap that never applied,
    which is the silent-wrong-state class this round keeps finding.
    """
    if not isinstance(raw, dict):
        return {}
    out: dict[str, float] = {}
    for k, v in raw.items():
        if isinstance(v, bool):
            continue
        try:
            ceiling = float(v)
        except (TypeError, ValueError):
            continue
        if ceiling > 0:
            out[str(k).strip().lower()] = ceiling
    return out


def resolve_adjacency(brand: str, edge: str) -> list[str]:
    """A brand and an edge type -> the authored neighbour slugs, or [] if the graph has none.

    THE ONE PLACE THE GRAPH IS WALKED for an adjacency ask. Returns DISPLAY NAMES rather than slugs
    or records. The only consumer is a brand allowlist interpolated into the generation prompt, and
    a slug reaches it as "taylor_stitch" — a string no merchant uses and no search matches. The
    score channel, which is what would want slugs, is deliberately not written by an adjacency ask.
    Falls back to the slug when a row carries no `full_name`, so a thin record still names something.

    Off-graph seeds return [] and that is a real outcome, not an error: 109 brands are in the graph
    and a user may name any brand at all. The reply has to be able to say so, which is why this
    returns a list rather than raising.
    """
    from services.fashion.brand_graph import get_brand_graph

    if not brand or edge not in _ADJACENCY_EDGES:
        return []
    try:
        neighbours = get_brand_graph().get_adjacencies(brand, edge=edge)
    except Exception as e:  # a graph load failure must not take the feedback path down with it
        logger.warning(f"mart: adjacency lookup failed for {brand!r}/{edge} ({e}); no neighbours")
        return []
    return [
        str(b.get("full_name") or b.get("brand") or "").strip()
        for b in neighbours
        if str(b.get("full_name") or b.get("brand") or "").strip()
    ]


def _is_off_graph(brand: str) -> bool:
    """Does the curated graph know this brand at all, by slug, full name or alias?

    The discriminator F4 turns on, and it is deliberately NARROWER than "the graph returned no
    neighbours". An ON-graph brand with no authored edges of the asked type is a CURATION gap: its
    row already carries a founder-authored `tier` and `taste_directions`, which is strictly better
    evidence than anything a merchant's product titles could infer. Sending that case to the
    Catalog would answer a question the graph could answer better, and would file an authored lane
    under `source: catalog`. It keeps today's honest decline; the opportunity is real and is a
    board item, not a silent widening of this pass.
    """
    from services.fashion.brand_graph import get_brand_graph

    try:
        return get_brand_graph().get_brand(brand) is None
    except Exception as e:
        # Fail CLOSED: a graph we cannot read is not evidence that a brand is off-graph, and
        # guessing "off-graph" would fire a network call on every ask during an outage.
        logger.warning(f"mart: graph membership check failed for {brand!r} ({e}); treating as on-graph")
        return False


def resolve_adjacency_with_source(brand: str, edge: str) -> tuple[list[str], str, dict[str, Any]]:
    """A brand and an edge -> (neighbour names, how they were derived, diagnostics).

    THE ONE PLACE THE TWO RESOLVERS ARE ORDERED, and the order is not negotiable: the graph is
    asked first and the Catalog only answers what the graph could not. Founder-authored adjacency
    outranks an inferred lane every time, so a brand in the graph never takes the Catalog path.

    Extends the resolver SET rather than restructuring the channel, per board id 25 — same
    `adjacency_asks` row, same allowlist, same downstream consumer. The row simply gains a `source`
    so the reply can hedge the inferred half (Marcus, board id 62) and the report can tell the two
    apart.
    """
    neighbours = resolve_adjacency(brand, edge)
    if neighbours:
        return neighbours, "graph", {"reason": "graph"}

    import utils.config as _config

    if not getattr(_config, "EURA_MART_F4_CATALOG_ADJACENCY", True):
        return [], _DEFAULT_SOURCE, {"reason": "f4_disabled"}
    if not _is_off_graph(brand):
        # On-graph seed, unauthored edge. See `_is_off_graph` — this is a curation gap and the
        # honest decline is still the right answer.
        return [], _DEFAULT_SOURCE, {"reason": "on_graph_unauthored_edge"}

    from services.mart.harness.catalog_adjacency import resolve_adjacency_via_catalog

    names, diag = resolve_adjacency_via_catalog(brand, edge)
    # The SOURCE stamp follows the ANSWER, not the attempt. A Catalog call that resolved nothing
    # leaves the row unstamped, so a reply for it takes the plain decline rather than a hedged
    # sentence about brands it does not have — the hedge qualifies a claim, and there is no claim.
    return (names, "catalog", diag) if names else ([], _DEFAULT_SOURCE, diag)


def _signal_card(payload: dict[str, Any] | None) -> dict[str, Any] | None:
    """The signalled item's renderable record, carried ON the turn (board #6 P18).

    `apply_signal` already resolves the full payload and then threw it away, so a turn kept only
    `ref` — and `ref` is the item's BRAND, not its title. The activity panel could therefore only
    ever say "not my style: Nautica" for a gesture on a specific Nautica tee, which is why the
    P2 mis-targeting was invisible in every report: P2 and P18 were hiding each other.

    A COPY of just the renderable fields, not the payload itself — the turn is serialized into
    the snapshot, and holding the live feed entry would balloon the blob and alias state that
    later regens mutate."""
    if not payload:
        return None
    keys = ("title", "name", "brand", "price", "image_url", "product_url", "retailer_url", "source", "look_id")
    card = {k: payload[k] for k in keys if payload.get(k)}
    return card or None


def _saved_key(payload: dict[str, Any]) -> tuple[str, str]:
    return (
        str(payload.get("title") or payload.get("name") or "").strip().lower(),
        str(payload.get("source") or payload.get("look_id") or "").strip().lower(),
    )


def _std_id(d: dict[str, Any]) -> tuple[str, str]:
    """Standalone item identity (title, source) — the L2 exclusion key (CD #229 D4). Matches
    feed_blend._identity and the sim's _item_id so the no-repeat window speaks one key across
    the surface, the blend, and the simulator.

    R3 Pass C (C3): that claim is now enforced rather than asserted — all six sites delegate to
    `harness/identity.normalize_key`, which is also what `_match_key` uses. Before this, the card
    RESOLVER unescaped entities and collapsed whitespace while this, the thing that PINS the
    resolved card, did neither: a gesture could resolve and still fail to exclude."""
    return product_identity(d)


def _std_shown_ids(feed: dict[str, Any] | None) -> set[tuple[str, str]]:
    """Standalone (non-look) item ids in a feed — the ONLY population the no-repeat window
    governs. Looks rotate on taste and their template may recur (CD #229 D2); they are never
    windowed. Ids missing a title or source are skipped (they can't be matched reliably)."""
    out: set[tuple[str, str]] = set()
    for e in (feed or {}).get("feed", []) or []:
        if e.get("type") == "look":
            continue
        k = _std_id(e)
        if k[0] and k[1]:
            out.add(k)
    return out


class Mart:
    """The feed-page surface: one object holding user STATE, exposing `.feed`, the four
    signal intakes, a saved collection, and `snapshot()` (the JSON contract both the
    harness report and the future app render). State layers OVER the base persona profile;
    `effective_profile()` projects it for the feed regen so `need_generator` and the base
    persona stay untouched."""

    def __init__(
        self,
        profile: dict[str, Any],
        *,
        looks: list[Any] | None = None,
        looks_count: int = 2,
        standalone_count: int = 7,
        budget_tier: str = "accessible",
        config: str = "brand_gate_filtered_sourced",  # CD #207 P0-A: mart feed sources graph-first
        with_taste: bool = True,
        grade_looks: bool = False,  # see build_blended_feed — one LLM call per look, no longer load-bearing
        resolve_links: bool = False,
        no_repeat_window: int = NO_REPEAT_WINDOW,  # CD #229 D1: exclude last N drops, then resurface (0 = off)
        state: dict[str, Any] | None = None,  # hydrate from a prior snapshot (persistence seam)
        # injectable seams (offline tests / A-B) ----------------------------
        search_fn: Any = None,
        need_completer: Completer | None = None,
        grade_completer: Completer | None = None,
        feedback_completer: Completer | None = None,
        judge_fn: Any = None,
        link_resolver: Any = None,
        use_vision: bool = True,
        # R3 Pass E Step 7: per-candidate diagnostics into `standalone_diag.per_need`. OFF by
        # default and deliberately so — the blend is persisted to `users.mart_state`, and this is
        # the only UNBOUNDED part of the row. Opt-in for the validation harness, which needs the
        # candidate array to measure a liked brand's RANK rather than its bare appearance.
        diagnostics: bool = False,
        vision_fn: Any = None,
        # R5 Pass E (E1, spec step 34) — THE CLOCK. `decay_score` and `score_for` have taken a
        # `now` since Step 5; `mart_scores()` did not, and the write side had no seam at all, so
        # EURA_MART_DISABLE_SCORE_DECAY=1 was the only way to get comparable runs. A callable
        # returning a tz-aware datetime, used by BOTH halves — see `_clock`.
        now_fn: Any = None,
    ) -> None:
        self.profile = dict(profile)
        self.looks = list(looks or [])
        # Gate 3b — the compiled intent contract, or None when the compiler is off or has not
        # run. Held rather than recomputed per drop: it is a property of what the user SAID,
        # which does not change between drops of one run.
        self.intent: Any = None
        self.looks_count = looks_count
        self.standalone_count = standalone_count
        self.budget_tier = budget_tier
        self.config = config
        self.with_taste = with_taste
        self.grade_looks = grade_looks
        self.resolve_links = resolve_links
        self.no_repeat_window = no_repeat_window

        # injectable seams
        self.search_fn = search_fn
        self.need_completer = need_completer
        self.grade_completer = grade_completer
        self.feedback_completer = feedback_completer
        self.judge_fn = judge_fn
        self.link_resolver = link_resolver
        self.use_vision = use_vision
        self.diagnostics = diagnostics
        self.vision_fn = vision_fn
        self.now_fn = now_fn

        # --- local sim STATE the signals reshape (persistence-agnostic) -----
        self.toward: dict[str, int] = {}  # affinity (positive + feedback toward), weighted
        self.away: dict[str, int] = {}  # soft de-emphasis (feedback away) -> promotes at threshold
        self.hard_rejections: list[str] = []  # explicit/typed-specific negatives -> immediate avoid
        self.interest: dict[str, int] = {}  # implicit taps -> nudges once accumulated
        # R3 validation (CD board id 23 item 1b): away terms the user stated ABSOLUTELY ("no more X",
        # "stop showing me X" -> the classifier's `eliminate` band). Persisted, because it is a
        # record of something the user said, and it is what promotes a term to `rejected` now that
        # a repetition COUNT no longer does.
        self.eliminated: list[str] = []
        # R5 Pass F (F1) — brand ADJACENCY asks, resolved. `[{"brand", "edge", "neighbours": [...]}]`.
        # A SEPARATE BUCKET, not a `toward` entry, and that is the whole mechanism: "who else makes
        # stuff like Filson" must reach the feed WITHOUT becoming a standing Filson affinity. The
        # neighbours are stored resolved because the graph read happens once, at the ask; re-walking
        # it on every `effective_profile` would make a report unattributable to the edge the user
        # actually asked for if the data changed underneath.
        #
        # PERSISTENCE: STANDING. Ruled by Marcus at board id 32 — an adjacency ask holds until the
        # user says otherwise, with no expiry window for TestFlight. CD had recommended it expire
        # after one drop, on the argument that a question has a shorter shelf life than a
        # constraint, and retracted it on the ruling: the original defect was writing the seed to
        # the WRONG channel (`toward`). This is the correct channel, and persisting a
        # correctly-shaped signal is not the same problem as persisting a wrongly-shaped one.
        # If a user reports an adjacency overstaying, add a window then — do not build one now.
        self.adjacency_asks: list[dict[str, Any]] = []
        # R5 Pass F (F2) — USER-STATED price ceilings. `{category_or_empty: float}`, where the
        # empty key is the global ceiling. PER-CATEGORY BECAUSE THE ARCHITECTURE ALREADY IS:
        # `resolve_budget_ceiling` has resolved per-category since #66 ("boots != tee"), so a
        # global-only design would have been the one needing new machinery, not this. A global
        # ask simply writes the empty key and applies to every category.
        #
        # PERSISTENCE: STANDING. Ruled by Marcus at board id 32 — a stated ceiling holds until
        # restated. One qualifier he named and it is NOT built: a ceiling scoped in TIME ("nothing
        # over a hundred FOR NOW") is not a standing global. The per-category key already handles
        # the item-scoped case ("nothing over a hundred on jackets"); the time-bounded case has no
        # mechanism, is deliberately out of scope, and is logged here rather than built.
        self.budget_ceilings: dict[str, float] = {}
        # Board id 11/16 — accumulated PRICE DIRECTION per category ("" = global). Signed step
        # count, positive meaning cheaper. Its own bucket rather than a mutation of
        # `budget_ceilings`, because a stated number and an unnumbered nudge are different kinds of
        # claim: the number is the user's word and must stay exactly what they said, while this is
        # a lever applied to whatever band the graph resolves.
        self.price_steps: dict[str, int] = {}
        # Board id 5/18 — live EVENTS, each stamped with the drop it was mentioned at so it can
        # expire. `[{"occasion": str, "when": str, "drop": int}]`. See `_OCCASION_WINDOW_DROPS`.
        self.occasions: list[dict[str, Any]] = []
        # Board id 23/26 — a verdict on the LAST drop, spent on the NEXT one. "" | positive |
        # negative.
        #
        # ONE-SHOT, CONSUMED BY `commit_drop`, which is what keeps it out of the expiry question
        # that occasions needed a ruling for: it is not a standing preference, it is a reaction to
        # one drop, and the drop it reacts to is over as soon as the next one is built.
        self.drop_sentiment: str = ""
        # R3 Pass E — the CONTINUOUS score ledger, which is what the rerank actually reads.
        # `{target: {"score": float, "ts": iso8601}}`, keyed by resolved brand SLUG / graph taste
        # TAG (never a display string — see `_score_targets`). The integer buckets above are
        # written in parallel for one release so the ten files pinning the `mart_signals()` list
        # contract keep passing; they are the legacy prompt channel, not the retrieval channel.
        self.brand_scores: dict[str, dict[str, Any]] = {}
        self.tag_scores: dict[str, dict[str, Any]] = {}
        # R4 Pass D (D1) — the THIRD score channel, keyed by GRAPH CANONICAL CATEGORY
        # (`brand_graph_schema.canonical_category`, so a need's `sweatpants` and the graph's
        # `joggers` are one key). Same `{target: {"score", "ts"}}` shape and the same single write
        # door as the other two; it is a separate BUCKET rather than a namespaced key inside them
        # because `_score_targets` must never be able to RESOLVE a term into it — a category can
        # only be written where the caller knows it is one (CD board id 23 ruling 2).
        self.cat_scores: dict[str, dict[str, Any]] = {}
        self.saved_collection: list[dict[str, Any]] = []  # explicit-positive items, persistent
        self.history: list[dict[str, Any]] = []  # interaction log (drives the activity panel)
        # no-repeat windowing (CD #229): per-drop standalone ids (the L2 window substrate) +
        # gesture-disliked item ids (TERMINAL excludes). Stored as [title, source] lists so they
        # round-trip through snapshot()/load_state as JSON. Liked terminals derive from saved.
        self.drops_shown: list[list[list[str]]] = []
        # Monotonic cadence counter. ``drops_shown`` is a bounded identity window in
        # production persistence and therefore cannot also be the all-time clock.
        self.drop_count: int = 0
        self.disliked_items: list[list[str]] = []
        # R3 Pass C (C5): the (brand, garment) families a dislike implies — a SOFT demote in
        # rotation, never an exclusion (Marcus R1). Separate from `disliked_items` because that
        # list's [title, source] shape is persisted and guarded on length.
        self.disliked_keys: list[list[str]] = []
        # board #6 P1 case (ii): gestures on a resolvable item that could not be keyed for
        # exclusion. Ruled "record nothing", so this is the only trace one leaves. Session-local
        # on purpose — it is a diagnostic, not state, and must never reach the feed.
        self.unpinnable_gestures: int = 0
        # R3 validation item 3: the last typed message, SESSION-LOCAL and never persisted (see
        # `snapshot`) so a later session's deliberate repeat is not mistaken for a retry.
        self._last_feedback: str | None = None

        self.feed: dict[str, Any] | None = None
        self.dirty: bool = True
        self.turn: int = 0
        if state:
            self.load_state(state)
        self._seed_declared_rejections()

    def _seed_declared_rejections(self) -> None:
        """R3 Pass E (CD ruling R-B): onboarding rejections take the ELIMINATION level.

        `profile["rejections"]` are explicit, pre-interaction declarations — the stated equivalent
        of "don't show me any more X" — so they seed at W_ELIMINATION rather than accumulating.

        SEEDS ONLY TARGETS THAT HAVE NO SCORE YET, and that is load-bearing rather than an
        optimisation. This runs after `load_state` on EVERY construction, so an unconditional
        assign would re-stamp -10 on every session open and silently wipe any correction the user
        had since made: declare "trendy" at onboarding, say "actually, more trendy" twice, reopen
        the app, and the ledger is back at -10 as if they had never spoken. That breaks §1's "no
        signal at any magnitude is irreversible" through the back door — the countervailing signal
        lands, persists, and is then overwritten by a declaration made once, long ago.

        Presence is the right test rather than a "seeded" flag: once the term has a score, the
        ledger is the live record of what the user thinks, and this function's job is done.

        The existing word-bounded post-fetch drop (`engine._apply_taste_sourcing`, fed by
        `mart_signals()["drop_exact"]`) STAYS as the backstop, and is not redundant: it carries the
        rejection-lexicon expansion — "fast fashion" fans out to sixteen retailer names — which the
        score path has no equivalent for, because those sixteen are not graph brands.
        """
        for term in self.profile.get("rejections") or []:
            for kind, key in _score_targets(term):
                bucket = self._score_bucket(kind)
                if key not in bucket:
                    bucket[key] = {"score": W_ELIMINATION, "ts": None}

    def _score_bucket(self, kind: str) -> dict[str, dict[str, Any]]:
        """kind -> the ledger bucket it writes to. The ONE place the mapping lives.

        R4 Pass D (D1). Before the `cat` channel there were two buckets and every site picked
        between them with an inline `if kind == "brand" else tag_scores` — three such sites, which
        is two more than can be widened safely. An unknown kind falls to `tag_scores` exactly as
        that inline ternary did, so the behaviour of the two shipped kinds is unchanged.
        """
        if kind == "brand":
            return self.brand_scores
        if kind == "cat":
            return self.cat_scores
        return self.tag_scores

    # -- persistence seam ---------------------------------------------------

    def load_state(self, state: dict[str, Any]) -> None:
        """Hydrate the reshape ledger + saved collection + the cadence state (feed/turn/dirty)
        from a prior snapshot — the persistence seam (harness: a dict; prod: Marcus's DB read).

        ONE consistent load key (CD #294 fix a): pass EITHER the serialized `ledger` sub-dict OR
        a full `snapshot()` — a full snapshot is unwrapped to its `ledger` here, so a caller never
        has to remember which shape hydrates. (The old lossy trap was hydrating from the `state`
        view, whose `away` is filtered below the promote threshold.)"""
        if isinstance(state.get("ledger"), dict):  # a full snapshot() was handed in — use its ledger
            state = state["ledger"]
        # Board #6 P1, A2.2: sanitize on READ as well as on write. A write-path-only guard leaves
        # any row written BEFORE it shipped feeding the search rerank forever, while looking
        # fixed — and `load_state` is an external-input boundary (prod hands it a DB blob), so it
        # has to defend itself regardless of what wrote the row. Defensive only today: measured 5
        # users carrying mart_state, ZERO with a non-empty ledger, so there is nothing to migrate.
        self.toward = _clean_bucket(state.get("toward"))
        self.away = _clean_bucket(state.get("away"))
        self.hard_rejections = _clean_terms(state.get("hard_rejections"))
        self.interest = _clean_bucket(state.get("interest"))
        # Absent on any ledger written before the R3 validation pass -> [], the same
        # absent-key-tolerant idiom `disliked_keys` established. A pre-cap blob can still carry an
        # accumulated -10, and `_is_rejected` reads the live score as well as this list, so
        # hydrating one does not silently un-reject a lane.
        self.eliminated = _clean_terms(state.get("eliminated"))
        # R5 Pass F (F1). Absent on every blob written before this change -> [], the same
        # absent-key-tolerant idiom `eliminated` and `disliked_keys` established. No migration:
        # there is nothing to derive an adjacency ask FROM, because no earlier mechanism recorded
        # one — the ask used to land in `toward` as a plain brand preference and is indistinguishable
        # there from a real one. Inventing asks out of toward entries would fabricate questions the
        # user never asked.
        self.adjacency_asks = _clean_adjacency_asks(state.get("adjacency_asks"))
        # R5 Pass F (F2). Absent-key tolerant, same idiom. A non-numeric or non-positive value
        # from a blob is dropped rather than coerced — a ceiling that cannot be compared to a
        # price is not a ceiling, and admitting one would filter nothing while reporting a cap.
        self.budget_ceilings = _clean_ceilings(state.get("budget_ceilings"))
        self.occasions = [
            {
                "occasion": str(o.get("occasion") or ""),
                "when": str(o.get("when") or ""),
                "drop": int(o.get("drop") or 0),
            }
            for o in (state.get("occasions") or [])
            if isinstance(o, dict) and str(o.get("occasion") or "").strip()
        ]
        self.drop_sentiment = str(state.get("drop_sentiment") or "").strip().lower()
        if self.drop_sentiment not in ("positive", "negative"):
            self.drop_sentiment = ""
        self.price_steps = {
            str(k).strip().lower(): int(v)
            for k, v in (state.get("price_steps") or {}).items()
            if isinstance(v, (int, float)) and not isinstance(v, bool)
        }
        # R3 Pass E — the continuous ledger. ABSENT on any blob written before this change, which
        # is the migration: derive it from the integer buckets at the gesture weight (±1 each,
        # which is exactly what those counts meant) rather than shipping a migration script for a
        # column that does not exist. Same absent-key-tolerant pattern `disliked_keys` established.
        #
        # The derived scores carry NO timestamp: they were never stamped, and inventing `now` would
        # make every legacy signal look freshly-expressed and reset a decay clock it never started.
        # A null `ts` reads as undecayed, matching `closet/confidence.decay`'s NULL handling.
        if "brand_scores" in state or "tag_scores" in state:
            self.brand_scores = _clean_scores(state.get("brand_scores"))
            self.tag_scores = _clean_scores(state.get("tag_scores"))
        else:
            self.brand_scores, self.tag_scores = {}, {}
            self._migrate_legacy_scores()
        # R4 Pass D (D1) — the `cat` channel hydrates on its OWN key, outside the migration branch
        # above. Deliberate: a pre-Pass-D blob has no category signal to migrate FROM (nothing ever
        # wrote one), so deriving it would be inventing state rather than recovering it. Absent ->
        # empty, the same absent-key-tolerant idiom `disliked_keys` established.
        self.cat_scores = _clean_scores(state.get("cat_scores"))
        self.saved_collection = list(state.get("saved") or [])
        self.history = list(state.get("history") or [])
        self.drops_shown = [[list(k) for k in d] for d in (state.get("drops_shown") or [])]
        self.drop_count = max(int(state.get("drop_count") or 0), len(self.drops_shown))
        self.disliked_items = [list(x) for x in (state.get("disliked_items") or [])]
        # Absent on any ledger written before C5 -> [] (the `or []` idiom every list bucket uses),
        # so a persisted blob hydrates without a migration.
        self.disliked_keys = [list(x) for x in (state.get("disliked_keys") or [])]
        # CD #294 fix (a) — LOAD-BEARING: restore the feed + turn + dirty so REOPENING a persisted
        # user returns the EXACT drop they left on. Without this, `feed` hydrates to None and the
        # first `ensure_feed()` REGENERATES — which burns SerpAPI/LLM AND advances the no-repeat
        # window before the user has acted, silently corrupting every multi-session run. Absent keys
        # (a legacy ledger) fall back to the constructor defaults (feed=None, turn=0, dirty=True), so
        # this stays backward-compatible with pre-#294 snapshots.
        if "feed" in state:
            self.feed = state.get("feed")
        if "turn" in state:
            self.turn = int(state.get("turn") or 0)
        if "dirty" in state:
            self.dirty = bool(state.get("dirty"))

    def _migrate_legacy_scores(self) -> None:
        """Derive the continuous ledger from a pre-Pass-E integer ledger.

        `toward` count n -> +n * W_GESTURE, `away` count n -> -n * W_GESTURE, `hard_rejections`
        -> the elimination level (they were already the "immediate avoid" bucket, and a declared
        rejection is an explicit statement, not an accumulated lean).

        Terms that route to neither a brand nor a tag are simply not carried — they stay in the
        integer buckets, which still feed the need-gen prompt. Migration is deliberately quiet
        about those: unlike a live signal write, an unroutable LEGACY term is expected in bulk
        (the buckets hold free text like "nothing flashy") and warning per term would bury the
        one warning that matters.
        """
        for term, n in (self.toward or {}).items():
            self._score(term, W_GESTURE * int(n or 0), _quiet=True)
        for term, n in (self.away or {}).items():
            self._score(term, -W_GESTURE * int(n or 0), _quiet=True)
        for term in self.hard_rejections or []:
            self._score(term, W_ELIMINATION, assign=True, _quiet=True)
        # Strip the timestamps the writes just stamped: these signals were expressed at an unknown
        # past time, and a fresh `ts` would tell the decay pass they are brand new.
        for bucket in (self.brand_scores, self.tag_scores):
            for v in bucket.values():
                v["ts"] = None

    # -- ledger writes ------------------------------------------------------

    def _bump(self, bucket: dict[str, int], term: Any) -> str:
        """The ONE way a term enters `toward` / `away` / `interest` (board #6 P1).

        Cleans via `_clean_term` and SKIPS anything that normalizes to empty rather than storing
        a blank key. Returns the key actually stored, or "" when nothing was — so a caller can
        build its reply from what landed instead of from what it hoped would land."""
        t = _clean_term(term)
        if not t:
            return ""
        t = _merge_spelling(bucket, t)
        bucket[t] = bucket.get(t, 0) + 1
        return t

    def _unbump(self, bucket: dict[str, int], term: Any) -> str:
        """The inverse of `_bump` — one count back off `toward` / `away` / `interest`.

        ROUTES THROUGH THE SAME CLEAN + MERGE PATH, which is the only reason it can find the key
        at all: `_bump` stores `_merge_spelling(_clean_term(term))`, so reversing on the raw term
        would miss every entry whose stored spelling differs from the one handed in — a silent
        no-op that leaves the count standing while the reply says it was undone.

        Deletes the key at zero rather than storing 0, so an undone term and a never-mentioned one
        serialize identically. A count that has already reached zero is left alone: this is an
        undo, not a negation, and it must never push a term into a direction the user never
        expressed."""
        t = _clean_term(term)
        if not t:
            return ""
        t = _merge_spelling(bucket, t)
        if bucket.get(t, 0) <= 0:
            return ""
        bucket[t] -= 1
        if bucket[t] <= 0:
            del bucket[t]
        return t

    def _remove_saved(self, payload: dict[str, Any]) -> bool:
        """Take one item off the saved shelf, keyed EXACTLY. Returns whether anything left.

        DELIBERATELY NOT `remove_saved`, which matches substrings via `_match_key` because it
        serves a human typing "take the boots off my list". An undo names one card and must remove
        exactly that card — a forgiving match here would quietly delete a second saved item that
        happened to share a word, and the user would never be told."""
        k = _saved_key(payload)
        if k == ("", ""):
            return False
        before = len(self.saved_collection)
        self.saved_collection = [s for s in self.saved_collection if _saved_key(s) != k]
        return len(self.saved_collection) < before

    def _remove_disliked(self, payload: dict[str, Any]) -> bool:
        """Lift an item's terminal exclusion. Returns whether one was actually lifted."""
        k = _std_id(payload)
        if not (k[0] and k[1]):
            return False
        row = [k[0], k[1]]
        if row not in self.disliked_items:
            return False
        self.disliked_items = [x for x in self.disliked_items if list(x) != row]
        # `disliked_keys` IS DELIBERATELY LEFT ALONE, and this is the one place undo is knowingly
        # incomplete. That bucket holds the C5 (brand, garment) demote family, and it is SHARED:
        # two disliked Filson jackets deposit one entry. Attributing an entry back to the item
        # being undone is not possible from what is persisted — `disliked_items` rows are
        # [title, source] and carry no brand, so there is no way to ask whether any OTHER dislike
        # still implies this family.
        #
        # SO THE RESIDUE IS THE SAFE ERROR. Leaving it means that family stays softly demoted after
        # an undo; removing it means silently lifting a demote a DIFFERENT dislike is still
        # earning, which the user has no way to see. A soft demote is a ranking nudge and never an
        # exclusion (Marcus, R1), so the item is fully shoppable again either way — which is what
        # the undo actually promised.
        return True

    def _score(
        self,
        term: Any,
        delta: float,
        *,
        assign: bool = False,
        brand_only: bool = False,
        category: bool = False,
        _quiet: bool = False,
    ) -> list[tuple[str, str]]:
        """The ONE way a continuous score is written (R3 Pass E). Returns the targets it landed on.

        `category` (R4 Pass D, D1) routes the term to the `cat` channel through
        `canonical_category` INSTEAD OF through `_score_targets`, and that bypass is the point
        rather than a shortcut. A garment category is not inferable from a string: `_parse_taste`
        matches by substring, so letting the ordinary router see category words would make
        "sweatshirts" reachable from any term containing it, and MEASURED, all 15 of
        `need_generator._CATEGORY_TERMS` resolve to no brand and no tag — the router has nothing to
        offer them. A category may only be written where the CALLER knows the term is one.

        Routes `term` through `_score_targets` to a brand slug or one-or-more graph taste tags,
        then ADDS `delta` — or ASSIGNS it when `assign=True`, which is how elimination works. A
        lane term hits every tag it resolves to, because a lane signal is meant to reach every
        brand in that lane.

        `brand_only` forwards to `_score_targets` — pass it wherever `term` IS a card's brand, so an
        off-graph brand no-ops instead of matching a tag by substring. See that docstring for why.

        AN OFF-GRAPH BRAND WRITE IS LOGGED, NOT SILENT. `_score_targets` returns [] for a term that
        is neither a graph brand nor a taste tag, and the score is dropped — brand targets are
        confined to the 105 graph slugs so an unbounded positive cannot attach to a retailer or to
        an adjective ("Huckberry", "Waxed"). But a dropped signal that says nothing is the exact
        silent-zero class this pass keeps finding, so it warns with the term and the lost delta.
        This is live today, not hypothetical: Alex Mill ships in the local Shopify index and has no
        graph record, so "I love Alex Mill" lands here.

        Floors at SCORE_FLOOR. No ceiling on the positive side — the sort reads a BOUNDED
        PROJECTION of this value (engine `_taste_tier`), so the ledger can stay honest about
        accumulated evidence without letting one heavily-liked brand monopolize a feed.

        NEGATIVE ACCUMULATION additionally caps at ACCUM_FLOOR (R3 validation, item 1): repetition
        can demote maximally and can never cross into removal, which only an `assign` — an explicit
        elimination — may do. Two properties are load-bearing and neither is obvious:

          MONOTONIC. The clamp can never RAISE a score. A term an eliminate already put at -10, hit
          with a further -5, must stay at -10; a naive `max(new, ACCUM_FLOOR)` would lift it to -7
          and make a lane MORE visible in response to a negative signal.

          POSITIVE-EXEMPT. The clamp applies only when `delta < 0`, so the +3 escape budget between
          SCORE_DROP_AT and SCORE_FLOOR is untouched and an elimination stays a threshold on a live
          value rather than becoming a latch (§1: no signal at any magnitude is irreversible).
        """
        targets = _cat_targets(term) if category else _score_targets(term, brand_only=brand_only)
        if not targets:
            t = _clean_term(term)
            if t and not _quiet:
                # A category that does not map is its own kind of nothing — `watches` is the one
                # need-gen term with no canonical form — and collapsing it into the two warnings
                # below would send a reader looking for a brand slug that was never in question.
                if category:
                    logger.warning(
                        "mart: category signal %+.1f on %r has no canonical graph category — dropped",
                        delta,
                        t[:60],
                    )
                    return []
                # Two different nothings, and the panel has to be able to say which. An unroutable
                # TASTE term is the ordinary case the G2 guard was written for; a refused OFF-GRAPH
                # BRAND is a gesture landing on a brand the graph cannot characterise, which is the
                # accepted TestFlight gap (CD board id 28) and becomes the Tier 3 discovery path.
                # Collapsing them would make the discovery worklist unreadable.
                if brand_only:
                    logger.warning(
                        "mart: gesture %+.1f on %r is an OFF-GRAPH BRAND — dropped, no lane written "
                        "(the item exclusion and the prompt bucket still carry the signal)",
                        delta,
                        t[:60],
                    )
                else:
                    logger.warning(
                        "mart: signal %+.1f on %r resolved to no brand slug and no taste tag — dropped "
                        "(off-graph brand or unauthored aesthetic; the term still reaches the need-gen prompt)",
                        delta,
                        t[:60],
                    )
            return []
        now = self._write_stamp()  # R5 Pass E (E1) — the write half of the clock seam
        for kind, key in targets:
            bucket = self._score_bucket(kind)
            base = 0.0 if assign else float((bucket.get(key) or {}).get("score") or 0.0)
            new = round(base + delta, 4)
            if not assign and delta < 0:
                # R5 Pass E (36d) — PER-CHANNEL. `kind` was already in scope here; the floor simply
                # was not asking which channel it was clamping.
                new = max(new, min(base, _accum_floor(kind)))
            bucket[key] = {"score": max(SCORE_FLOOR, new), "ts": now}
        return targets

    def _clock(self) -> Any:
        """This Mart's notion of NOW, or None for wall clock — R5 Pass E (E1).

        ON THE INSTANCE, NOT ONLY ON THE PARAMETER, and that is the part that makes a replay
        trustworthy rather than merely possible. `effective_profile` reads scores through
        `mart_scores()` AND through `mart_signals()` -> `_withdrawn` -> `score_for`. Threading `now`
        only into the first would make ONE call decay two ways — half at simulated time, half at
        wall clock — and produce a confidently wrong number with no tell. That is the silent-failure
        class this round has hit repeatedly, so the clock is a property of the Mart and every
        read-time consumer inside it asks the same question.

        Returns None when unset, which is exactly what `decay_score` already means by "no now given",
        so an unconfigured Mart is byte-identical to before.
        """
        return self.now_fn() if self.now_fn else None

    def _resolve_now(self, now: Any) -> Any:
        """Resolve the instant a read should use — R5 Pass E (E1), board id 48 item 2a.

        FORBIDS THE CONFLICT rather than documenting a precedence order. CD's argument is the right
        one: once the object has a clock, a caller disagreeing with it is a bug and not a feature.
        An instance clocked at +42 with a call passing +90 would read two instants in one chain,
        which is the same split-clock hazard the instance clock was introduced to eliminate between
        `mart_scores` and `_withdrawn` — reintroduced one level up.

        A LOUD FAILURE, because the quiet version of this defect is the one this round keeps
        finding. Nothing in production passes `now` to any of these methods and no driver sets
        `now_fn` today, so this can only fire on a replay that contradicts itself.
        """
        if now is not None and self.now_fn is not None:
            raise ValueError(
                "Mart has a now_fn and an explicit now was passed — two clocks in one read. "
                "Advance the Mart's clock instead of overriding it per call."
            )
        return now if now is not None else self._clock()

    def _write_stamp(self) -> str:
        """The ISO stamp a score write records. The write half of the same seam — `_days_since` needs
        a datetime and a stored `ts` needs a string, so the conversion lives here rather than making
        every caller remember which side it is on."""
        dt = self._clock()
        return dt.isoformat() if dt is not None else _utc_now_iso()

    def score_for(self, kind: str, key: str, *, now: Any = None) -> float:
        """Read one target's DECAYED score. The read seam."""
        return decay_score(
            self._score_bucket(kind).get(str(key).strip().lower()), now=self._resolve_now(now), kind=kind
        )

    # -- state projection ---------------------------------------------------

    def effective_profile(self, *, now: Any = None) -> dict[str, Any]:
        """The base persona profile with the nudge ledger PROJECTED on top — the feed
        regen's input. CONSERVATIVE (CD #195/#200): `toward` -> preference; `away` is a
        soft "less X" lean until seen PROMOTE_THRESHOLD times, then a hard rejection; a
        hard rejection (explicit/typed-specific negative) is immediate; implicit interest
        nudges only once it reaches INTEREST_THRESHOLD. `need_generator` is never touched."""
        from services.fashion.color_vocab import is_color_term
        from services.mart.harness.brand_gate import _parse_taste

        prof = dict(self.profile)
        prefs = list(prof.get("preferences", []) or [])
        rej = list(prof.get("rejections", []) or [])
        color_prefs: list[str] = []

        # CD #223/#225 Part C: route a COLOR signal ('earth tones') to the color channel, not
        # the style-preference bucket where it dilutes the style lane (#173 orthogonal axes).
        # Style takes precedence — a term that resolves to a style tag is the lane, never a color.
        def _toward(term: str) -> None:
            (color_prefs if (not _parse_taste(str(term)) and is_color_term(term)) else prefs).append(term)

        for term in self.toward:
            # R4 Pass D (D2) — a term the score ledger has since gone negative on is no longer a
            # preference. See `_withdrawn`.
            if not self._withdrawn(term):
                _toward(term)
        for term in self.away:
            rej.append(term) if self._is_rejected(term) else prefs.append(f"less {term}")
        for term in self.hard_rejections:
            rej.append(term)
        for term, count in self.interest.items():
            if count >= INTEREST_THRESHOLD and not self._withdrawn(term):
                _toward(term)

        # R5 Pass F (F1) — THE ADJACENCY BRANDS REACH THE GENERATOR, and they reach it as an
        # ALLOWLIST rather than as taste. OBSERVED, Pass C probe on Cole: "who else makes stuff like
        # Filson" served a Filson cap on the next drop, because the only channel the ask could reach
        # was the one that says "more of this brand". The five authored neighbours were unreachable.
        #
        # WHY `adjacency_brands` AND NOT `preferences`. A preference string is taste language the
        # generation prompt blends with everything else; a neighbour set is a bounded list of brand
        # names that answer one question the user asked. Folding them into `preferences` would make
        # "who else is like Filson" indistinguishable, one drop later, from "I love Patagonia,
        # Taylor Stitch, Red Wing and Timberland" — four standing affinities the user never stated.
        # That is the same over-claim as writing the seed to `toward`, one hop downstream.
        #
        # THE SEED IS NEVER IN THE ALLOWLIST. `who else` excludes the brand asked about; a list
        # containing Filson is how the observed defect would come back through the new channel.
        adjacency_brands: list[str] = []
        for ask in self.adjacency_asks:
            seed = str(ask.get("brand") or "").strip().lower()
            for n in ask.get("neighbours") or []:
                if str(n).strip().lower() != seed:
                    adjacency_brands.append(str(n))
        if adjacency_brands:
            prof["adjacency_brands"] = _dedup(adjacency_brands)
        if self.adjacency_asks:
            # R5 Pass F (F5) — THE PROVENANCE, carried separately from the allowlist because the two
            # answer different questions. `adjacency_brands` is the flat, seed-excluded list the
            # generation prompt consumes; this is the structure the REPORT needs — which seed, which
            # edge, what the graph returned. OBSERVED at board id 36: the first live F1 probe served
            # two brands from Filson's lateral set and criterion 2 could not be filed, because both
            # were also in the persona's existing lane and nothing on the report could separate
            # "the mechanism worked" from "the lane pool produced them unaided".
            prof["adjacency_asks"] = [dict(a) for a in self.adjacency_asks]
        # R5 Pass F (F2) — the user-stated ceilings reach the generator, where
        # `resolve_budget_ceiling`'s per-category machinery has been waiting for a number it could
        # never be given. Absent-key, so a profile with no stated ceiling is byte-identical.
        if self.budget_ceilings:
            prof["budget_ceilings"] = dict(self.budget_ceilings)
        if self.price_steps:
            prof["price_steps"] = dict(self.price_steps)
        # THE NEGATIVE LEVER. `commit_drop` already regenerates WITHOUT `hold_shape`, so the slots
        # are free to re-plan on every weekly drop — "release the shape" would have been a no-op,
        # and I had it backwards when I scoped this. What a vague negative actually needs is for
        # the generator to be TOLD the last drop missed, so it varies the mix rather than
        # re-planning the same seven slots against the same taste line.
        if self.drop_sentiment == "negative":
            prof["drop_missed"] = True
        if live := self._live_occasions():
            prof["occasions"] = [{"occasion": o["occasion"], "when": o["when"]} for o in live]
        prof["preferences"] = _dedup(prefs)
        prof["rejections"] = _dedup(rej)
        if color_prefs:
            # Colors the user LIKED in-mart (toward/interest) are a PREFERENCE signal — route them
            # to the distinct `preferred_colors` axis, NOT `color_palette.best_colors` (which is the
            # selfie color ANALYSIS: what FLATTERS him). `need_generator._color_guidance` reads both
            # and renders them as separate labeled lines (eura-board #42->#43), so behavioral color
            # preferences no longer get laundered as an analysis result. Union with any onboarding
            # preferred_colors already on the base profile.
            prof["preferred_colors"] = _dedup(list(prof.get("preferred_colors") or []) + color_prefs)
        # CD #207 P0-C: structured signals for the SEARCH-side taste rerank (distinct from
        # the prompt projection above). `away` always DEMOTES (a dial-down, even once
        # promoted in the prompt — never a hard block here); only explicit rejections DROP;
        # `toward` (+ accumulated interest) BOOST + prefer the graph. need_generator stamps
        # these onto each Need's user_context so the engine's graph_prefer stage can read them.
        prof["mart_signals"] = self.mart_signals()
        # R3 Pass E — the continuous ledger, carried alongside the list-shaped signals. This is what
        # the post-fetch rerank actually sorts on; `mart_signals` remains the prompt + look channel.
        prof["mart_scores"] = self.mart_scores(now=now)  # R5 Pass E (E1)
        return prof

    def mart_signals(self) -> dict[str, list[str]]:
        """The reshape ledger as the SEARCH-rerank contract (CD #207 P0-A/P0-C):
        toward = boost/graph-prefer, away = demote, drop = hard reject.

        R3 Pass B (Step 14a) — a fourth key, `drop_exact`, carries the profile's DECLARED
        rejections, which were not previously represented here at all. This was a hole, not a
        refinement: the ledger buckets are all populated by in-mart gestures, so a rejection the
        user stated up front (Richard's profile literally reads
        `rejections: ["fast fashion", "trendy"]`) reached ONLY the need-generator AVOID prompt line
        and never the search path at all. The gate saw no away terms and no drop terms, so the
        Problem 7 acceptance criterion — "every rejection term resolves" — would have passed
        against an EMPTY ledger while the feed kept shipping the rejected thing.

        `drop_exact` is a SEPARATE key from `drop` because it is matched WORD-BOUNDED, while `drop`
        keeps its shipped substring semantics. That split is load-bearing, not tidiness: the roster
        declares rejections like "tight", and a substring test drops "Watertight Shell Jacket" on a
        persona who only ever said they dislike tight clothes.

        What a declared rejection then DOES — drop or demote — is decided at the point of use, not
        here: `_apply_taste_sourcing` drops a term that names a brand and demotes one that only
        resolves to a taste posture (CD board #7). This method just reports the ledger honestly.
        `_clean_term` normalizes on the way in, the same choke point the counted buckets use
        (board #6 P1)."""
        declared = [t for r in (self.profile.get("rejections") or []) if (t := _clean_term(r))]
        # R4 Pass D. TWO filters on the toward lane, and they are different rulings.
        #
        #   D2 — a term the score ledger has gone negative on is dropped (`_withdrawn`). This dict
        #   is the GATE's contract, so a withdrawn brand was still being handed to `select_brands`
        #   as an active positive lane after the user disliked it three times.
        #
        #   D3 — an accumulated INTEREST term that names a garment CATEGORY is dropped from THIS
        #   dict and kept in `effective_profile["preferences"]`. The same C2 treatment Pass C
        #   applied to lane terms: the gate resolves toward terms through `_parse_taste`, and
        #   MEASURED, no category term resolves there — so a raw `sneakers` reaching the gate was
        #   inert at best and joined-parse fodder at worst, while the need-gen PROMPT is the one
        #   channel that reads raw language and keeps it. The resolved form of a category is the
        #   `cat` score channel (D1), which the gate now reads properly.
        _interest_toward = [
            t
            for t, c in self.interest.items()
            if c >= INTEREST_THRESHOLD and not self._withdrawn(t) and not _cat_targets(t)
        ]
        # Gate 4a — the COMPILED avoids, a fifth bucket and a deliberate widening of this
        # contract. It is separate from `drop_exact` because that is what the user TYPED and
        # this is what the compiler EXTRACTED, and an audited rejection has to be able to say
        # which. Present-only: absent entirely when the compiler is off or resolved nothing, so
        # every existing consumer sees a byte-identical four-key dict.
        #
        # WIDENING THIS DICT IS GUARDED ON PURPOSE. `set(mart_signals) <= SIGNAL_KEYS` exists so
        # a new signal class cannot be added without the look path being taught to read it —
        # and the guard is right: the look half runs the same `_apply_taste_sourcing`, so
        # teaching it is adding the key to SIGNAL_KEYS, which is done in the same commit.
        avoids = [c for a in (getattr(self.intent, "hard_avoids", None) or []) if (c := _clean_term(a))]
        return {
            "toward": _dedup([t for t in self.toward if not self._withdrawn(t)] + _interest_toward),
            "away": _dedup(list(self.away)),
            "drop": _dedup(list(self.hard_rejections)),
            "drop_exact": _dedup(declared),
            **({"hard_avoids": _dedup(avoids)} if avoids else {}),
        }

    def mart_scores(self, *, now: Any = None) -> dict[str, dict[str, float]]:
        """The CONTINUOUS ledger as the rerank contract (R3 Pass E) — `{"brand": {...}, "tag": {...}}`.

        A SEPARATE channel from `mart_signals()` rather than two more keys on it, for a reason the
        existing guard test states: `set(mart_signals) <= SIGNAL_KEYS` exists so a new signal class
        cannot be added without the look path being taught to read it. That guard is right, and the
        honest answer here is that scores are a different SHAPE (target -> float, keyed on resolved
        slugs) from the four list-of-free-text buckets, not a fifth bucket. Ten test files pin the
        list contract; widening it would break them for no gain.

        Flattened to bare floats — the timestamps are the decay input and stay in the ledger, so a
        consumer cannot accidentally sort or compare on them.

        DECAYED at read time (Step 5), and emitted only where the decayed magnitude still clears
        SCORE_EPSILON — so a faded target simply stops appearing rather than shipping a ~0.0 that
        every consumer would then have to know to ignore.

        R4 Pass D (D1) adds a third key, `cat`, PRESENT-ONLY — emitted solely when a category score
        survives decay. Same reason as the ledger's present-only serialization: every consumer that
        spreads or compares this dict (`looks_resolver`, the frozen arms, `feed._spec_scores`) sees
        a byte-identical two-key shape until a category signal actually exists.
        """
        at = self._resolve_now(now)  # R5 Pass E (E1): one clock per read — see `_resolve_now`
        cat = {k: s for k, v in self.cat_scores.items() if (s := decay_score(v, now=at, kind="cat"))}
        return {
            "brand": {k: s for k, v in self.brand_scores.items() if (s := decay_score(v, now=at, kind="brand"))},
            "tag": {k: s for k, v in self.tag_scores.items() if (s := decay_score(v, now=at, kind="tag"))},
            **({"cat": cat} if cat else {}),
        }

    def _withdrawn(self, term: str) -> bool:
        """Has the SCORE ledger overtaken this `toward` term — i.e. does the user no longer want it?

        R4 Pass D (D2). `toward` is an integer COUNT and nothing ever decrements it: a like bumps it,
        and a dislike writes to `brand_scores` and `disliked_items` and touches it not at all. So the
        two channels drift apart in one direction only. MEASURED, two likes then three dislikes on
        one brand:

            brand:nike  +2.0 -> -1.0        the score channel nets out correctly
            toward      {'Nike': 2}         unchanged, and still projected as a PREFERENCE

        The ledger went on telling the need generator that Nike is a stated preference, and went on
        handing it to the gate as an active toward lane, after the user had said no to it three
        times. Same defect class as `away_magnitudes` (a magnitude-bearing signal read through a
        counter), on the positive side, where nobody had looked.

        THE SCORE IS AUTHORITATIVE and this method is only how the LIST channel learns to read it.
        Suppression is not deletion: the count stays in the ledger as the record of what the user
        did, and one later like lifts the score back above zero and the term returns on its own.
        Nothing latches.

        NO EVIDENCE IS NOT NEGATIVE EVIDENCE, and this is the half the tests caught me getting
        wrong. Two distinct states read as "not positive" and only ONE of them is a withdrawal:

          the term resolves to no target at all — Pass G measured 62.5% of ledger terms here;
          the term resolves, but nothing has ever WRITTEN those targets — score 0.0 by absence.

        The first cut treated both as withdrawn, which muted `old-money` on a ledger where the user
        had never expressed anything against it, purely because a caller had set the count directly.
        A withdrawal now requires a target that has actually been written AND a decayed max that is
        STRICTLY negative — so an exact cancellation (one like, one dislike, net 0.0) also survives,
        because net-zero evidence is not a "no" either.
        """
        targets = _score_targets(term)
        written = [self.score_for(kind, key) for kind, key in targets if self._score_bucket(kind).get(key)]
        if not written:
            return False
        return max(written) < 0.0

    def _is_rejected(self, term: str) -> bool:
        """Has this away term been ELIMINATED, as opposed to dialled down?

        R3 validation, CD board id 23 item 1b. This replaces `away[term] >= PROMOTE_THRESHOLD` at
        both doors that used it — `state_view` and `effective_profile`. The count was magnitude-
        blind, so two SOFT dial-downs (-6.0, which the gate correctly only demotes) told the
        need-gen prompt the user had REJECTED the lane. That is the R2-era count policy disagreeing
        with the score model — the same shape board id 12 found at `brand_gate.py:505`, at the door
        Pass G did not touch. Both doors now say what the gate says.

        Two disjuncts, and the second is not redundant:
          - the recorded `eliminate` band, which is the only signal an UNROUTABLE term has;
          - the live score crossing SCORE_DROP_AT, which covers declared-rejection seeds, the
            legacy-ledger migration, and any blob written before ACCUM_FLOOR existed.
        `any` rather than `all` across a lane's tags, matching the gate's max-magnitude read (G8).
        """
        if term in self.eliminated:
            return True
        return any(self.score_for(kind, key) <= SCORE_DROP_AT for kind, key in _score_targets(term))

    def away_magnitudes(self) -> dict[str, dict[str, float]]:
        """Per away TERM, the DECAYED score of every target it resolves to.

        R3 validation, CD board id 23 item 2. `away` is a COUNT, and a count cannot tell a soft
        dial-down from an elimination — the two render identically in every surface a reviewer
        reads. That cost the board-21 run its reading: three arms carrying -5, -10 and -5 all
        showed `away {rugged workwear: 1}`, and the arm that ELIMINATED 55 brands across five
        shelves was recorded as the demote path. Same defect class as Pass F F1.2 (a
        magnitude-bearing signal projected through a counter), one surface further out.

        A term that resolves to NO score target maps to `{}` — deliberately present-and-empty
        rather than absent, because "this term reaches the need-gen prompt and nothing else" is a
        fact a reviewer needs, and 62.5% of measured away terms are in that state (Pass G §3.2).
        An absent key would read as "no data" and send them looking for a number that does not
        exist.

        R5 Pass A (Problem 14) — SCOPE, stated because it was read as wider than it is. This is a
        TERM -> RESOLUTION map, not a view of demotion state. It is keyed by what the USER SAID,
        it iterates `self.away` and nothing else, and its zero-valued and `{}` entries (the
        majority) are its actual value: they say which declared terms enforce nothing. A card
        negative writes `brand_scores` + `disliked_items` and never touches `away`, so this
        method is structurally incapable of seeing that channel. `demotions` is the complete
        demotion view; see `state_view`."""
        out: dict[str, dict[str, float]] = {}
        for term in self.away:
            out[term] = {f"{kind}:{key}": self.score_for(kind, key) for kind, key in _score_targets(term)}
        return out

    def demotions(self) -> dict[str, float]:
        """EVERY actively-demoted target, whatever channel wrote it — the complete demotion view.

        R5 Pass A (Problem 14). `away_scores` reads the score ledger through `self.away`, so a
        target demoted by a channel that does not write an away TERM is invisible in it. Measured:
        `mart_surface` returned `away_scores: {}` for a user carrying `brand:aime_leon_dore` at
        -4.0 from four card negatives. The accumulated demotion existed only in the report ledger,
        and reading the state block alone produced a wrong verdict on whether the negative path
        fired at all.

        THE RELATIONSHIP TO `away_scores`, stated because "two partial views" is the failure this
        exists to end: this is a STRICT SUPERSET OF THE NEGATIVE CONTENT of `away_scores`, and
        `test_demotions_is_a_strict_superset_of_away_scores_negatives` pins it. Both read the same
        decayed seam (`score_for` -> `decay_score`) over the same three buckets, so any target
        `away_scores` can show below zero is by construction present in a bucket and appears here
        at the same value — plus every target the away channel cannot reach. It is NOT a superset
        of `away_scores` outright and is not trying to be: that method's non-negative and unresolved
        entries are term-keyed facts about declared vocabulary, not demotions.

        Keyed `kind:key` exactly as `away_scores` keys its inner dicts, so the two read in one
        vocabulary. Strictly negative — an exact cancellation (one like, one dislike, net 0.0) is
        not a demotion, the same reading `_withdrawn` takes.

        Iterates the buckets DIRECTLY rather than through `score_for`, which lowercases its key on
        read while the write path stores whatever `_score_targets` produced. That asymmetry
        predates this method; iterating raw keys means a target written under a non-lowercase key
        is surfaced here rather than silently dropped, which is the safe direction for a view whose
        whole job is completeness.
        """
        out: dict[str, float] = {}
        for kind, bucket in (("brand", self.brand_scores), ("tag", self.tag_scores), ("cat", self.cat_scores)):
            for key, entry in bucket.items():
                score = decay_score(entry, now=self._clock(), kind=kind)
                if score < 0:
                    out[f"{kind}:{key}"] = score
        return dict(sorted(out.items(), key=lambda kv: kv[1]))

    def state_view(self) -> dict[str, Any]:
        """A legible snapshot of the reshape ledger (for the turn report + the delta).

        `disliked` is the ITEM-level ledger (CD board id 2 / P1). It is a separate bucket from
        away/rejected on purpose — a card negative hard-excludes the exact product and never
        the brand (CD #229 D3) — but leaving it out of this view made a correct write look like
        a dropped one: the surface replied "I won't show that one again" while away and rejected
        both read empty. Rendered as "title | source" (the exclusion key) to stay legible.

        `away_scores` is ADDITIVE beside the counts, not a replacement for them — the count is
        still the record of how many times the user said it, and `mart_sim` / `sandbox` /
        `mart_variance_probe` all serialize this view into stored artifacts. See
        `away_magnitudes` for why it exists. It covers every away term, promoted or not, so a
        reviewer reads one block instead of cross-referencing the blend summary.

        `demotions` (R5 Pass A, Problem 14) is the COMPLETE demotion view and the field to read
        when the question is "is anything demoted": `away_scores` answers a different question —
        which declared TERMS resolve to what — and cannot see a demotion that no away term
        produced. Always present, possibly empty, matching `away_scores`' own contract: a missing
        key would read as "no data" on exactly the question this pass exists to make answerable."""
        return {
            "toward": dict(self.toward),
            "away": {t: w for t, w in self.away.items() if not self._is_rejected(t)},
            "away_scores": self.away_magnitudes(),
            "demotions": self.demotions(),
            "rejected": [t for t in self.away if self._is_rejected(t)] + list(self.hard_rejections),
            # len==2 guard mirrors _terminal_excludes — a hydrated ledger is external input.
            "disliked": [f"{x[0]} | {x[1]}" for x in self.disliked_items if len(x) == 2],
            "interest": dict(self.interest),
            "saved_count": len(self.saved_collection),
        }

    def snapshot(self) -> dict[str, Any]:
        """The surface as data — the CONTRACT the harness report AND the future app render.
        `state` round-trips through `load_state` (the persistence seam)."""
        return {
            "profile": self.profile,
            "effective_profile": self.effective_profile(),
            "state": self.state_view(),
            "dirty": self.dirty,
            "feed": self.feed,
            "saved": list(self.saved_collection),
            "history": list(self.history),
            # the serializable ledger (what prod persists / hydrates) — the ONE load key
            # `load_state` consumes. CD #294 fix (a): the feed + cadence state (turn/dirty)
            # travel WITH the ledger so a reopened session restores the exact drop the user
            # left on (no silent regen). `feed` is already plain JSON (blend entries are dicts).
            "ledger": {
                "toward": dict(self.toward),
                "away": dict(self.away),
                "hard_rejections": list(self.hard_rejections),
                "interest": dict(self.interest),
                "eliminated": list(self.eliminated),
                # R5 Pass F (F1) — see `adjacency_asks` in __init__ for why this is its own bucket
                # rather than a `toward` entry, and for the open persistence ruling.
                "adjacency_asks": [dict(a) for a in self.adjacency_asks],
                # R5 Pass F (F2) — see `budget_ceilings` in __init__ for the open persistence ruling.
                "budget_ceilings": dict(self.budget_ceilings),
                # PRESENT-ONLY, following `cat_scores`: a user who never nudged price serializes a
                # byte-identical ledger, which matters because this dict is persisted into
                # `users.mart_state`.
                **({"price_steps": dict(self.price_steps)} if self.price_steps else {}),
                **({"drop_sentiment": self.drop_sentiment} if self.drop_sentiment else {}),
                # PRESENT-ONLY, and EXPIRED ONES ARE NOT WRITTEN BACK. An event that has aged out
                # is not history worth keeping — it is a standing instruction we have stopped
                # following, and leaving it in the blob invites a future reader to honour it.
                **({"occasions": [dict(o) for o in self._live_occasions()]} if self._live_occasions() else {}),
                # R3 Pass E — the continuous ledger. Written alongside the integer buckets for one
                # release; `load_state` derives them from toward/away when absent, so a blob
                # written before this change hydrates without a migration script.
                "brand_scores": {k: dict(v) for k, v in self.brand_scores.items()},
                "tag_scores": {k: dict(v) for k, v in self.tag_scores.items()},
                # R4 Pass D (D1). PRESENT-ONLY, following the `shopify_local` / engine-provenance
                # convention: a user who has never triggered a category write serializes a
                # byte-identical ledger, which matters more than usual because this dict is
                # persisted into `users.mart_state`.
                **({"cat_scores": {k: dict(v) for k, v in self.cat_scores.items()}} if self.cat_scores else {}),
                "saved": list(self.saved_collection),
                "history": list(self.history),
                "drops_shown": [[list(k) for k in d] for d in self.drops_shown],
                "drop_count": self.drop_count,
                "disliked_items": [list(x) for x in self.disliked_items],
                "disliked_keys": [list(x) for x in self.disliked_keys],
                "feed": self.feed,
                "turn": self.turn,
                "dirty": self.dirty,
            },
        }

    # -- no-repeat windowing (CD #229) --------------------------------------

    def _terminal_excludes(self) -> set[tuple[str, str]]:
        """Liked (-> saved shelf) + disliked (gesture) items — TERMINAL, never re-shown in the
        feed (CD #229 cross-cut 2 + D3). They BYPASS the N-week window: a like leaves the churn
        for the shelf (and boosts the lane), a dislike is a 'no' we never re-surface for freshness."""
        out: set[tuple[str, str]] = set()
        for s in self.saved_collection:
            k = _std_id(s)
            if k[0] and k[1]:
                out.add(k)
        for x in self.disliked_items:
            if len(x) == 2 and x[0] and x[1]:
                out.add((x[0], x[1]))
        return out

    def reactions(self) -> dict[tuple[str, str], str]:
        """Which cards the user has already reacted to — `{identity: "positive"|"negative"}`.

        READ-ONLY, and derived rather than stored: the two terminal sets ARE the reaction state
        (`saved_collection` is what a like leaves behind, `disliked_items` what a dislike does), so
        a third set recording the same fact could only ever drift from them.

        WHY IT LEAVES THE ENGINE AT ALL. The app's card lock lived in React state, so an app
        restart re-opened every card and a second tap wrote a second weight. The client cannot fix
        that from its own memory — only the server knows. `app_feed` re-keys this onto the wire
        `product_id` and the client seeds its lock from it.

        KEYED WITH `product_identity`, the one shared normalizer (R3 Pass C), because `app_feed`
        computes the same key off the FEED ENTRY to join the two. `disliked_items` rows are already
        stored in that keyspace (`_std_id` is `product_identity`); saved payloads are raw feed
        entries, so they normalize the same way. Looks take `("look", look_id)` — a look reacts as
        a unit (CD #200) and has no (title, source) of its own.

        A DISLIKED LOOK IS NOT REPRESENTABLE HERE, and that is honest rather than overlooked: the
        look arm of `apply_signal` writes to `away` and records nothing identifying the look, so
        there is no membership to report. It would need a new persisted set, which belongs to undo
        (Item 2), not to this. The client simply gets no prior state for that one case."""
        out: dict[tuple[str, str], str] = {}
        for saved in self.saved_collection:
            if not isinstance(saved, dict):
                continue
            look_id = str(saved.get("look_id") or "").strip().lower()
            key = ("look", look_id) if look_id else product_identity(saved)
            if key[0] and key[1]:
                out[key] = "positive"
        # len==2 guard mirrors `_terminal_excludes` — a hydrated ledger is external input.
        for item in self.disliked_items:
            if len(item) == 2 and item[0] and item[1]:
                out[(item[0], item[1])] = "negative"
        return out

    def _live_occasions(self) -> list[dict[str, Any]]:
        """The occasions still worth serving — mentioned within the last `_OCCASION_WINDOW_DROPS`.

        COUNTED IN DROPS, NOT DAYS, and `drops_shown` is the counter: it is already persisted,
        already the mart's cadence unit, and needs no clock. See `_OCCASION_WINDOW_DROPS` for why a
        date was rejected as the mechanism.

        A ledger restored with no `drops_shown` (a legacy blob, a reset) reads every occasion as
        current rather than as expired. That is the safe direction: serving a wedding one drop too
        long is a mild irrelevance, while silently dropping one the user is counting on is the
        failure they would actually notice."""
        # ``len(drops_shown)`` remains a useful compatibility clock for old
        # ledgers and deterministic harnesses that construct the window
        # directly. Persisted production ledgers use the monotonic counter once
        # the identity window has been capped.
        now = max(self.drop_count, len(self.drops_shown))
        return [o for o in self.occasions if now - int(o.get("drop") or 0) < _OCCASION_WINDOW_DROPS]

    def exclusion_set(self) -> set[tuple[str, str]]:
        """Standalone items to keep OUT of the next drop: TERMINAL (liked/disliked, forever) +
        the last `no_repeat_window` drops' items (NEUTRAL, resurface after the window). CD #229
        D4: the L2 key is the exact product id (title, source); nothing coarser is windowed.
        `no_repeat_window=0` disables only the NEUTRAL window — terminal excludes always apply."""
        excl = self._terminal_excludes()
        n = self.no_repeat_window
        if n and self.drops_shown:
            for drop in self.drops_shown[-n:]:
                excl |= {(x[0], x[1]) for x in drop if len(x) == 2}
        return excl

    def _terminal_variant_excludes(self) -> set[tuple[str, str]]:
        """The VARIANT twin of `_terminal_excludes` — R6 C2.

        Same population (saved + gesture-disliked), keyed on `(stem, merchant)` instead of
        `(title, source)`, so a rejection of `Premier Low Top | Tobacco` also covers Hickory and
        Camel. Returned as a SEPARATE set rather than merged into `_terminal_excludes`, because the
        two are consulted at different breadths: the exact key governs the neutral no-repeat window
        as well, and the variant key must never reach it (see `variant_key`'s module docstring — a
        colourway resurfacing after N weeks is churn working as designed).

        `disliked_items` stores `[title, source]` pairs, so the stem is recomputed from the stored
        title rather than persisted alongside it. That is deliberate: a stored stem would freeze the
        vocabulary at the moment of the dislike, and an item rejected before a colourway word was
        added to `COLOURWAY_TOKENS` would keep the old, weaker key forever.
        """
        from services.mart.harness.variant_key import variant_key, variant_keys

        # The saved half is a list of product dicts, which is exactly `variant_keys`' contract
        # (including its skip-the-unkeyable rule). The disliked half is `[title, source]` PAIRS,
        # so it is rebuilt into the dict shape below rather than duplicating that rule here.
        out: set[tuple[str, str]] = variant_keys(self.saved_collection)
        for x in self.disliked_items:
            if len(x) == 2 and x[0] and x[1]:
                k = variant_key({"title": x[0], "source": x[1]})
                if k[0] and k[1]:
                    out.add(k)
        return out

    def demote_keys(self) -> set[tuple[str, str]]:
        """The `(brand, garment)` families the user has rejected an item from — R3 Pass C (C5),
        Problem 6, under Marcus R1 DEMOTE semantics.

        A dislike on one Nautica tee sinks other Nautica tees below fresh candidates; it does not
        drop them. Demote costs nothing when the pool is deep (the item sinks, another wins the
        slot) and nothing when the pool is thin (it still ships rather than the slot dying) — which
        is the property that matters given the measured pool-depth cliff (see `_rotate_picks`).
        Drop would have been cheap on the Nautica evidence (zero legitimate items removed across
        the arc) and expensive in general: `(taylor stitch, shirt)` covers six distinct titles in
        the corpus and `(todd snyder, shirt)` six more, so one dislike would have cost the user
        five shirts he never rejected.

        D3 is intact: this is never brand-level. `(nautica, tee)` says nothing about a Nautica
        sport coat, and the arc confirms the separation — the four tees all key `tee`, the Linen
        Deck Short keys `shorts`, the Brielle keys `coat`."""
        return {(x[0], x[1]) for x in self.disliked_keys if len(x) == 2 and x[0] and x[1]}

    def _prior_drop_brands(self) -> set[str]:
        """Brands filling the CURRENT (about-to-be-replaced) drop's standalone slots — the soft
        brand-diversity nudge (CD #229 D4): don't fill the same need from the same brand two
        drops running when an on-taste alternative exists. Soft (a candidate reorder), never an
        exclusion — an alternative wins only if one exists.

        Normalized with `normalize_key`, the SAME transform `_rotate_picks` applies to a candidate's
        brand before testing membership. This set is produced here and consumed there, so the two
        must agree: built with a bare `.strip().lower()`, an entity-encoded or double-spaced brand
        ("A&amp;F", "Taylor  Stitch") would land in the set in a form the candidate side can never
        match, and the demote would silently stop firing for exactly the brands whose names carry
        punctuation."""
        out: set[str] = set()
        for e in (self.feed or {}).get("feed", []) or []:
            if e.get("type") == "look":
                continue
            b = normalize_key(e.get("brand"))
            if b:
                out.add(b)
        return out

    def shown_total(self) -> int:
        """Distinct standalone items shown across ALL drops (the sim's coverage read)."""
        seen: set[tuple[str, str]] = set()
        for drop in self.drops_shown:
            seen |= {(x[0], x[1]) for x in drop if len(x) == 2}
        return len(seen)

    def _record_drop(self) -> None:
        """Log the just-built feed's standalone ids as one drop (the window substrate)."""
        self.drops_shown.append([list(k) for k in _std_shown_ids(self.feed)])
        self.drop_count += 1

    # -- feed regen ---------------------------------------------------------

    def _prior_need_categories(self) -> tuple[str, ...]:
        """The category slots the CURRENT feed is built from, in order — Issue 2's input.

        Read off `standalone_diag.per_need` rather than off the shipped items, and that matters: a
        need whose pick was dropped by a filter still HELD a slot, and rebuilding from the items
        would silently retire exactly the categories that had a bad drop. Deduped preserving order
        because a drop legitimately carries two needs in one category (Marcus's arcs run two
        `shirts` needs), and the generator is told to return one object per listed category — so a
        repeated name would quietly shorten the drop."""
        per_need = ((self.feed or {}).get("standalone_diag") or {}).get("per_need") or []
        out: list[str] = []
        for row in per_need:
            cat = str(row.get("category") or "").strip()
            if cat and cat not in out:
                out.append(cat)
        return tuple(out)

    def _held_categories(self, trace: dict[str, Any] | None = None) -> tuple[str, ...]:
        """The held shape, with one slot SUBSTITUTED for a category the user just asked for by name.

        R5 PASS C §22c. R4 Pass B's Issue 2 pinned the drop's category slots to the previous drop's,
        so a typed signal re-plans the QUERY inside each slot instead of re-planning which slots
        exist. That ruling is right and stays — 100% feed turnover from one comment was the thing it
        fixed. But it has a consequence nobody measured until now: a slot the SEED DROP did not
        choose can never come into existence, whatever the user says afterwards.

        Measured on Richard, six drops. His seed drop chose denim, shirts, knitwear, accessories,
        outerwear, sneakers, tees, and every later drop carries the same seven. He owns suede chelsea
        boots and held a minimalist lane throughout, and no chelsea could ever be proposed, because
        there was no `boots` slot to propose one into. The control is in the same data: "running
        shoes" re-planned the SNEAKERS slot's query and served an ALD/New Balance running shoe, and
        "scarves" re-planned ACCESSORIES and served three different scarves on three drops. Both
        worked. Both had a slot. The footwear role was never unsteered — the steer landed in a slot
        that existed, and the slot he wanted did not.

        So: HOLD THE SIZE, NOT THE MEMBERSHIP. One slot may move; the rest hold. A nudge still does
        not re-plan the spread.

        ONLY A `slot` ROUTE MAY SUBSTITUTE. A material term routes as a MODIFIER over a bounded set
        of categories, and those are slots it wants to SHADE, not slots it is asking to exist —
        "more linen" is not a request for a knitwear slot. Letting a modifier create one would
        rebuild §22b's smear out of a different part.

        WHAT MAY BE DISPLACED is a Taste Ledger question, not a ranking one. The weakest slot is the
        lowest-scoring need on the previous drop — but that is a machine's opinion about one pick,
        and a slot can grade badly while being the one he keeps saving from. Any category carrying a
        live positive `cat` score is exempt: that channel is written by his own gestures and decayed
        at read time, so it says "he has reacted well in this slot recently", which outranks a
        quality grade.

        NO PRIOR SCORES -> APPEND rather than substitute. A restored or post-reset state has no
        `per_need` to score, and refusing a named request because the diagnostics are missing would
        be the worst of both.
        """
        held = self._prior_need_categories()
        if not held:
            return held
        from services.mart.harness.need_generator import ROUTE_SLOT, route_toward_term

        wanted: list[str] = []
        for term in self.mart_signals().get("toward") or []:
            route = route_toward_term(term)
            if route["kind"] != ROUTE_SLOT:
                continue
            wanted += [c for c in route["categories"] if c not in held and c not in wanted]
        if not wanted:
            return held
        new = wanted[0]  # one slot may move, per the ruling above
        protected = {c for c, s in (self.mart_scores().get("cat") or {}).items() if s > 0}
        per_need = ((self.feed or {}).get("standalone_diag") or {}).get("per_need") or []
        scored = {str(r.get("category") or ""): r.get("overall") for r in per_need if r.get("overall") is not None}
        candidates = [c for c in held if c not in protected and c in scored]
        if not candidates:
            if trace is not None:
                trace["slot_substitution"] = {"added": new, "displaced": None, "reason": "nothing displaceable"}
            return (*held, new)
        weakest = min(candidates, key=lambda c: scored[c])
        if trace is not None:
            trace["slot_substitution"] = {
                "added": new,
                "displaced": weakest,
                "score": round(float(scored[weakest]), 3),
                "protected": sorted(protected & set(held)),
            }
        return tuple(new if c == weakest else c for c in held)

    async def regenerate(
        self, *, exclude: set[tuple[str, str]] | None = None, hold_shape: bool = False
    ) -> dict[str, Any]:
        """Rebuild `.feed` from the current (effective) state — pure passthrough to the on-main
        blend assembler with the Mart's seams, so the feed never diverges from `blended_feed`.

        No-repeat windowing (CD #229): the exclusion is computed from Mart STATE
        (`exclusion_set`) — the last N drops (neutral) plus terminal liked/disliked items — so
        the surface and the sim share ONE window definition and it moves to prod cadence (#182)
        with the object. L1 rotation (need persists, product rotates) happens down in
        `build_feed`, which skips excluded exact products and soft-demotes the prior drop's
        brands. `exclude=` is still accepted (merged in) for a caller that wants extra ids.
        Each rebuild RECORDS its shown ids as the next drop."""
        from services.mart.harness.feed_blend import build_blended_feed

        excl = self.exclusion_set()
        if exclude:
            excl |= {(x[0], x[1]) for x in exclude}
        soft_demote_brands = self._prior_drop_brands()
        shape_trace: dict[str, Any] = {}
        self.feed = await build_blended_feed(
            self.effective_profile(),
            self.looks,
            looks_count=self.looks_count,
            standalone_count=self.standalone_count,
            budget_tier=self.budget_tier,
            config=self.config,
            grade_looks=self.grade_looks,
            with_taste=self.with_taste,
            resolve_links=self.resolve_links,
            exclude=excl,
            soft_demote_brands=soft_demote_brands,
            # R4 Pass B (Issue 2): pin the category slots to the drop being replaced, so a typed
            # signal re-plans the QUERY inside each slot instead of re-planning which slots exist.
            # Empty on the first build (no prior feed) and on a plain weekly drop.
            # R5 Pass C §22c: the SIZE is held, not the membership — a category he asked for BY NAME
            # displaces the weakest slot he has not reacted well in. See `_held_categories`.
            hold_categories=self._held_categories(trace=shape_trace) if hold_shape else (),
            # CD Pass C (C5): (brand, garment) families the user rejected an item from — a SOFT
            # sink in rotation, never an exclusion (R1). Same channel shape as soft_demote_brands.
            demote_keys=self.demote_keys(),
            # R6 C2 — the VARIANT twin of `excl`. Additive: `excl` is unchanged and this set is
            # consulted alongside it at the admit sites. It carries TERMINAL excludes only, never
            # the neutral window.
            #
            # `terminal_exclude=` used to sit here too, carrying the gesture-rejected subset to the
            # LOOK half. That half no longer takes per-card channels, so the parameter is gone
            # rather than passed and ignored. `_terminal_excludes()` is still live — it feeds `excl`
            # for the standalone half above, which is where a thumbs-down belongs.
            exclude_variants=self._terminal_variant_excludes(),
            search_fn=self.search_fn,
            need_completer=self.need_completer,
            grade_completer=self.grade_completer,
            judge_fn=self.judge_fn,
            link_resolver=self.link_resolver,
            use_vision=self.use_vision,
            diagnostics=self.diagnostics,
            vision_fn=self.vision_fn,
        )
        # R5 Pass C §22c — the substitution has to be READABLE, per Amendment 2's per-sub-change
        # instrumentation. Stamped onto the drop rather than logged, so a validation arc can say
        # WHICH slot moved and what it displaced; absent when nothing moved, which keeps the
        # presence-is-the-signal contract the rest of `standalone_meta` already holds to.
        if shape_trace and isinstance(self.feed, dict):
            self.feed.setdefault("standalone_meta", {})["slot_substitution"] = shape_trace["slot_substitution"]
        self.dirty = False
        self._record_drop()
        return self.feed

    async def ensure_feed(self) -> dict[str, Any]:
        """Return the CURRENT feed, building one only if none exists yet (first load).

        CD #210/#212 cadence fix: `dirty` is a STATUS ("a drop is pending"), NOT a rebuild
        trigger. A stale-but-present feed is returned AS-IS — it must not silently rebuild
        on the next tap (that folded accumulated gestures in at a random moment and made the
        digest mutate while `regenerated` said false). Only an explicit rebuild —
        `apply_feedback` (the deliberate nudge), `commit_drop` (the weekly/manual drop), or a
        direct `regenerate()` — rebuilds the feed and clears `dirty`. Gestures only LOAD the
        next drop; those three FIRE it."""
        if self.feed is None:
            await self.regenerate()
        return self.feed  # type: ignore[return-value]

    # -- card resolution (a ref -> taste terms + a saved payload) -----------

    # Match strength, board #6 P2. Higher wins; the BEST across the whole feed wins, not the
    # first hit in feed order. Identity beats containment, and a title beats a brand at every
    # strength — a brand token is shared by every item of that brand, so it can only ever
    # identify a card by accident.
    _M_TITLE_EXACT = 100
    _M_ID_EXACT = 95  # look_id / look name
    _M_TITLE_SUB = 60
    _M_SOURCE_EXACT = 40
    _M_BRAND_EXACT = 20
    _M_SOURCE_SUB = 15
    _M_BRAND_SUB = 10

    @staticmethod
    def _match_score(kl: str, field: str, exact_w: int, sub_w: int) -> int:
        if not field:
            return 0
        if kl == field:
            return exact_w
        return sub_w if (kl in field or field in kl) else 0

    def _resolve_card(self, ref: Any) -> tuple[str, list[str], dict[str, Any] | None]:
        """Resolve a card/look reference against the current feed. A LOOK reacts as a UNIT
        (CD #200) -> its taste_lane is the term. An item -> its brand. An unresolved ref is
        treated as a raw brand/term so signals still work (e.g. 'not Nike').

        Board #6 P2 — SCORE-AND-RANK, not first-match-wins. The old resolver ran an exact pass
        then a forgiving substring pass, testing [title, brand, source] with `any()` inside each
        entry, so there was no field precedence at all and the winner was whichever entry came
        EARLIER IN FEED ORDER. The exact pass was fine; the substring pass matched `field in kl`
        on the BRAND, so "Nautica crew" hit the Nautica linen deck short sitting at a lower
        index. A user taps one card and a different card is silently rejected.

        This is not an edge case: a real card string essentially never equals the stored title
        verbatim, so the substring pass is the operative path in practice.

        Board #12: both the ref AND every feed field go through `_match_key`, so an
        entity-encoded string on either side still matches. Previously an encoded ref could
        never resolve — the gesture no-opped honestly (post-A2.4) but was silently lost.

        R3 Pass C (C4), two changes:

        (1) A ref carrying a real IDENTITY — `(title, source)` — short-circuits the whole
            score-and-rank pass. A caller that knows which card was tapped should not have its
            intent re-derived from a display string.

        (2) A STRING ref that TIES across several cards now resolves to NOTHING. The old
            strictly-greater rule kept the first card in feed order, which reads as deterministic
            and is actually a coin flip: replaying Richard's arc through this resolver, his four
            "Nautica" taps produced ONE tee exclusion and one sport-coat mis-target, because a bare
            brand ref scores identically against every card of that brand. That is the P2
            mis-target class surviving for brand-shaped refs. An ambiguous ref is now an honest
            no-op the activity panel shows, not a silent guess."""
        feed = (self.feed or {}).get("feed", []) or []

        # (1) Identity ref — exact, unambiguous, and the contract prod will inherit.
        if isinstance(ref, dict) and ref.get("title") and ref.get("source"):
            want = product_identity(ref)
            for e in feed:
                if e.get("type") != "look" and product_identity(e) == want:
                    return ("item", [e.get("brand") or ref.get("title")], e)
            return ("term", [str(ref.get("title"))], None)

        key = ""
        if isinstance(ref, dict):
            key = str(ref.get("look_id") or ref.get("name") or ref.get("title") or ref.get("brand") or "")
        else:
            key = str(ref or "")
        kl = _match_key(key)
        if not kl:
            return ("term", [], None)

        best: tuple[int, dict[str, Any] | None] = (0, None)
        ties = 0
        for e in feed:
            if e.get("type") == "look":
                score = max(
                    self._match_score(kl, _match_key(e.get("look_id")), self._M_ID_EXACT, self._M_TITLE_SUB),
                    self._match_score(kl, _match_key(e.get("name")), self._M_ID_EXACT, self._M_TITLE_SUB),
                )
            else:
                score = max(
                    self._match_score(kl, _match_key(e.get("title")), self._M_TITLE_EXACT, self._M_TITLE_SUB),
                    self._match_score(kl, _match_key(e.get("source")), self._M_SOURCE_EXACT, self._M_SOURCE_SUB),
                    self._match_score(kl, _match_key(e.get("brand")), self._M_BRAND_EXACT, self._M_BRAND_SUB),
                )
            if score > best[0]:
                best = (score, e)
                ties = 1
            elif score and score == best[0]:
                ties += 1

        e = best[1]
        if e is None:
            return ("term", [key], None)
        # (2) Ambiguous — the ref describes several cards equally well, so it identifies none of
        # them. Reported as unresolved rather than resolved-to-the-first.
        if ties > 1:
            logger.info("mart: ambiguous ref %r matched %d cards equally — resolving to nothing", key, ties)
            # A distinct KIND, not just "term": `payload is None` already routes this to the
            # unresolved branch, but the panel must be able to say WHICH kind of nothing happened —
            # "no such card" and "that named four cards" are different user-facing facts.
            return ("ambiguous", [key], None)
        if e.get("type") == "look":
            terms = [t for t in [e.get("taste_lane"), e.get("palette")] if t]
            return ("look", terms or [key], e)
        return ("item", [e.get("brand") or key], e)

    def _resolution(self, term: Any, targets: list[tuple[str, str]], *, toward: bool) -> str:
        """What `term` actually reached — the read behind the honest reply (R5 Pass B, B4).

        PURE, and it must stay that way: `_score` has already run and written by the time this is
        called, so this only reports. It never writes, and it must never be the thing that decides
        where a signal goes.

        `targets` is `_score`'s own return value, so bucket 1 is not a re-derivation — it is the
        same answer the ledger acted on, which is the whole point of reading a value that was
        already on the wire rather than recomputing one that might disagree with it.

        THE AWAY SIDE HAS NO `RES_NONE`, and that is a fact about `effective_profile` rather than an
        omission. Every away term is projected into the generation prompt: `_is_rejected` decides
        whether it lands in `rejections` or as `less {term}` in preferences, but one of the two
        always happens, and the same is true of every `hard_rejections` entry. So an away term that
        moves no score target is still carried, and telling the user otherwise would be the
        under-claim this whole change exists to prevent.

        THE COLOUR BUCKET IS A DEVIATION FROM THE RULING AS WRITTEN, flagged rather than smuggled.
        CD board id 5 ruling A1 defines bucket 3 as "no score target, counted=FALSE — the honest
        miss". A colour term satisfies that literally and IS NOT A MISS: `effective_profile` routes
        it to `preferred_colors`, a real channel that `need_generator._color_guidance` reads. Under
        the literal rule "more navy" would be told it did nothing, which is a third dishonesty of
        exactly the kind ruling A1 was issued to close. Reported to CD.
        """
        if targets:
            return RES_SCORE
        t = _clean_term(term)
        if not t:
            return RES_NONE
        if not toward:
            return RES_PROMPT
        from services.mart.harness.need_generator import classify_directions

        res = classify_directions({"toward": [t]}).get(t) or {}
        if res.get("class") == "color":
            return RES_COLOR
        # R5 Pass F (F0). THE MIRROR OF THE PASS B OVER-CLAIM, and the answer was already on the
        # wire. `classify_directions` returns `route` on the same dict this line has always read
        # `counted` off; the routing outcome has been in hand here since Pass C §22b and was
        # discarded. So bucket 3 said "that's not a lane I can pin down yet" over `scarves`, which
        # had pinned down the scarves slot — an UNDER-claim, said in the voice of an honest hedge.
        #
        # For an unresolved term `route != ROUTE_NONE` IS `counted` (need_generator §22b defines it
        # that way), so this splits an existing bucket on a value it already agreed with rather
        # than introducing a second opinion about where a term went.
        if res.get("counted"):
            from services.mart.harness.need_generator import ROUTE_NONE

            return RES_PROMPT if res.get("route", ROUTE_NONE) == ROUTE_NONE else RES_ROUTED
        return RES_NONE

    # -- signal intake (the four signals, CD #200) --------------------------

    async def apply_feedback(self, message: str, *, regen_now: bool = True, ack: str = "") -> dict[str, Any]:
        """TYPED FEEDBACK (signal 1) — the only text input. Broad leans compound; a
        specific typed dislike is a hard avoid (matching the explicit-negative gesture)."""
        await self.ensure_feed()  # need the feed for brand context + a v0 for the delta
        self.turn += 1
        # R3 validation, CD board id 23 item 3 — THE DUPLICATE GUARD.
        #
        # Board id 21's arm 3 sent this message twice and nothing said so. The waste was not the
        # cost of the call: two `strong` dial-downs summed to the elimination floor, the count door
        # promoted on the second bump, and the first rebuild's seven picks were recorded as a drop
        # and excluded from the second by the no-repeat window. A duplicate is not a duplicate
        # result — it is a doubled magnitude and a burned drop.
        #
        # The window is SESSION-LOCAL and RECENCY-BASED, per CD's constraint: it is not persisted
        # (see `snapshot`), so reopening the app and repeating yourself lands, and any intervening
        # gesture or drop clears it. No wall clock is involved — a time-based window would make a
        # run a function of when it was executed, which board id 1 §9 rules out for this harness.
        if message == self._last_feedback:
            logger.warning("mart: duplicate feedback %r within one turn window — ledger unchanged", message[:60])
            resumed = self.dirty  # the previous attempt wrote the ledger and never finished its rebuild
            return await self._commit_turn(
                {
                    "turn": self.turn,
                    "kind": "feedback",
                    "message": message,
                    # HARNESS/DEBUG string, not coaching copy — same treatment as the unresolved-ref
                    # reply above. The board's ask was that a duplicate be DETECTABLE, so it says
                    # what happened rather than echoing the original reply and looking like a
                    # second, successful nudge.
                    "reply": "You just said that — I already have it. Nothing changed.",
                    "duplicate": True,
                    # A retry can arrive because the FIRST call died inside the rebuild, after the
                    # ledger was written (the writes below precede `_commit_turn`). Anthropic serves
                    # `need_generation` and `feed_judge`, so an auth/credit/rate failure lands
                    # exactly there. Blocking that retry outright would leave the ledger saying
                    # "less rugged workwear" over a feed still full of it — a silent wrong state,
                    # which is worse than the duplicate. So: never re-write the ledger, but DO
                    # finish the rebuild the first attempt owed.
                    **({"resumed": True} if resumed else {}),
                },
                regen_now=regen_now and resumed,
                dirties=False,  # nothing changed, so nothing new to rebuild
            )
        fb = await classify_feedback(message, feed=self.feed, completer=self.feedback_completer)
        # R3 Pass E: typed feedback carries MAGNITUDE, and the magnitude is what makes spoken
        # language outrank taps without a priority rule.
        #
        # `fb.weights` is the parsed strength; a term missing from it takes the SOFT tier, which is
        # the whole flag-off path and also the safety net for any term the model returned without a
        # strength. An `eliminate` ASSIGNS rather than adds — "I said never" is not "ten small
        # dislikes", and assignment is what makes ten-likes-immunity structurally impossible.
        # R5 Pass B (B4): term -> what it actually reached. Built from the `_score` return, which
        # was computed and thrown away at all three call sites below, plus one pure classification
        # for the toward lane. Nothing new is computed for the ledger; only the reply reads this.
        resolution: dict[str, str] = {}
        for t in fb.toward:
            self._bump(self.toward, t)
            resolution[t] = self._resolution(t, self._score(t, fb.weights.get(t, W_SOFT)), toward=True)
        for t in fb.away:
            key = self._bump(self.away, t)
            w = fb.weights.get(t, -W_SOFT)
            resolution[t] = self._resolution(t, self._score(t, w, assign=w <= W_ELIMINATION), toward=False)
            # R3 validation (CD board id 23 item 1b): record the BAND, not just the count. This is
            # the only durable trace that the user said something absolute, and it is what lets an
            # UNROUTABLE term ("nothing flashy", "techwear") promote — 62.5% of measured away terms
            # resolve to no score target (Pass G §3.2), so a score-only predicate would leave the
            # majority of eliminations unable to promote at all.
            if key and w <= W_ELIMINATION and key not in self.eliminated:
                self.eliminated.append(key)
        for t in fb.target_negative:
            self._add_hard_rejection(t)
            # A typed SPECIFIC negative is the existing "immediate avoid" bucket — explicit
            # language, not an accumulated lean — so it takes the elimination level by ASSIGNMENT.
            resolution[t] = self._resolution(t, self._score(t, W_ELIMINATION, assign=True), toward=False)
        # R5 Pass F (F1) — the adjacency asks. Recorded AFTER the three direction loops and
        # deliberately outside them: an adjacency ask writes no score and moves no lane, so it must
        # not touch `_score`, `_bump`, or `resolution`. It is a question, and the ledger records
        # that the question was asked and what the graph answered.
        adjacency: list[dict[str, Any]] = []
        for ask in fb.adjacent:
            # R5 Pass F (F4) — graph first, Catalog for the off-graph remainder. See
            # `resolve_adjacency_with_source` for why that order is fixed.
            neighbours, source, adj_diag = resolve_adjacency_with_source(ask["brand"], ask["edge"])
            row = {"brand": ask["brand"], "edge": ask["edge"], "neighbours": neighbours}
            if neighbours and source in _ADJACENCY_SOURCES:
                # PRESENT-ONLY, and only on an answered ask. An unanswered row carrying
                # `source: graph` would report a resolver that ran and found nothing as though it
                # had authored the emptiness.
                row["source"] = source
            # R5 Pass F (F4, board id 66) — THE REASON RIDES THE ROW, because logging it was not
            # enough. CD's F4 probe could not be filed: the report rendered one string,
            # "✗ NO NEIGHBOURS", for nine distinct failure paths, and four of them are different
            # findings with different owners — `f4_disabled`/`client_unconfigured` means F4 never
            # ran and the probe tested nothing, `no_products` is a Shopify coverage fact, `no_lane`
            # is a gap in OUR lexicons, `no_candidates` is a curation gap.
            #
            # I wrote at id 63 that the resolution "logs it". It did. The report reads the PROFILE,
            # not the log, so the value stopped one layer short of where it was needed — the exact
            # shape this round has now found seven times, committed by the person who wrote the
            # rule about it.
            if adj_diag.get("reason"):
                row["reason"] = str(adj_diag["reason"])
            if adj_diag.get("latency_ms") is not None:
                # PRESENT-ONLY, so a graph-resolved row carries no timing. The graph lookup is
                # in-memory and a number next to it would invite comparison with a network call.
                # On a persisted row this is the latency of the resolution WHEN IT HAPPENED, which
                # is the right reading: an ask is resolved once and then rides subsequent drops.
                row["latency_ms"] = float(adj_diag["latency_ms"])
            adjacency.append(row)
            if source == "catalog":
                # The latency question board id 34 could not settle on paper, answered by the
                # mechanism's own first arc rather than by a bespoke timing probe.
                logger.info(
                    "mart: adjacency ask %r/%s resolved via CATALOG in %sms — %d neighbour(s), lane=%s",
                    ask["brand"],
                    ask["edge"],
                    adj_diag.get("latency_ms"),
                    len(neighbours),
                    (adj_diag.get("lane") or {}).get("directions"),
                )
            if not neighbours:
                # The honest miss on this channel. It used to name two possible causes in prose
                # because it could not tell them apart; F4's resolver returns the reason, so the
                # line now RECORDS which one happened. The distinctions are all different facts:
                # an on-graph seed with no authored edge is a curation gap, `no_products` is a
                # Shopify coverage fact, `no_lane` is a gap in our own lexicons, and
                # `no_candidates` means the lane read fine and the graph had nothing on it.
                logger.info(
                    "mart: adjacency ask %r/%s resolved to no neighbours — reason=%s",
                    ask["brand"],
                    ask["edge"],
                    adj_diag.get("reason"),
                )
            self.adjacency_asks = [
                a
                for a in self.adjacency_asks
                if not (a["brand"].lower() == row["brand"].lower() and a["edge"] == row["edge"])
            ]
            self.adjacency_asks.append(row)
        # R5 Pass F (F2) — the stated ceilings. Like the adjacency asks, these write no score and
        # move no lane: a price ceiling is a CONSTRAINT, not a taste, and routing it through the
        # taste ledger is precisely the defect (the literal string "nothing over 100 dollars" sat
        # in the rejection bucket enforcing nothing).
        for b in fb.budget:
            self.budget_ceilings[b["category"]] = b["ceiling"]
        # Board id 11/16 — the unnumbered price nudge. Same standing as the ceilings above: a
        # constraint, not a taste, so it writes no score and moves no lane.
        #
        # ACCUMULATES AND IS CLAMPED AT WRITE TIME. Repeating yourself has to mean something — the
        # user said it again because the last drop was still too dear — but a directionless nudge
        # must not be able to walk a band to zero over a long session, so the stored value is
        # bounded rather than the applied one. Storing an unbounded count and clamping only on read
        # would make three "cheaper"s and thirty indistinguishable in the ledger while looking
        # identical in the feed, which is the kind of state nobody can debug later.
        for d in fb.price_direction:
            step = 1 if d["move"] == "cheaper" else -1
            nxt = self.price_steps.get(d["category"], 0) + step
            nxt = max(-_PRICE_STEPS_MAX, min(_PRICE_STEPS_MAX, nxt))
            if nxt:
                self.price_steps[d["category"]] = nxt
            else:
                # Back to neutral — drop the key rather than storing 0, so an unnudged category and
                # one nudged back to centre serialize the same way.
                self.price_steps.pop(d["category"], None)
        # Board id 5/18 — the events. Same standing as the ceilings and the price nudge: a
        # constraint on what to propose, never a taste. CLAUDE.md is explicit that taste extraction
        # must not infer preference from an occasion request, and this is the channel that makes
        # obeying that possible — before it, "wedding" had nowhere to go but `toward`.
        #
        # STAMPED WITH THE CURRENT DROP COUNT, which is what lets it expire without a clock.
        # Re-mentioning an occasion RE-STAMPS it rather than duplicating: saying "that wedding is
        # coming up" again is the same event, freshly urgent, not a second wedding.
        for occ in fb.occasions:
            key = occ["occasion"].lower()
            self.occasions = [o for o in self.occasions if str(o.get("occasion", "")).lower() != key]
            current_drop = max(self.drop_count, len(self.drops_shown))
            self.occasions.append({"occasion": occ["occasion"], "when": occ["when"], "drop": current_drop})
        # Board id 23/26 — the sentiment, recorded ONLY when the message named nothing.
        #
        # A message that DID name something is already being acted on through its own channel, and
        # "less preppy" carries an obvious negative feeling that must not ALSO trigger a
        # shake-up — the user gave a precise instruction, not a verdict on the whole drop.
        # `feedback_is_unactionable` is the same predicate the acknowledgment uses, so the two
        # cannot both claim the same turn.
        if fb.sentiment and feedback_is_unactionable(fb):
            self.drop_sentiment = fb.sentiment
        # The ledger is now written. Arm the guard HERE, before the rebuild, not after it — the
        # rebuild is the part that fails (it is the only part that calls out to Anthropic), and a
        # guard armed after it would miss the exact retry it exists to catch.
        self._last_feedback = message
        reply = _feedback_reply(
            fb.toward,
            fb.away + fb.target_negative,
            resolution,
            adjacency=adjacency,
            budget=fb.budget,
            references=fb.references,
            feed_brands=_feed_brands(self.feed),
            price_direction=fb.price_direction,
            occasions=fb.occasions,
            # Only when nothing was named — same condition as the ledger write above, so the reply
            # can never promise a shake-up the state did not record.
            sentiment=fb.sentiment if feedback_is_unactionable(fb) else "",
        )
        # Board id 20 — the minimal acknowledgment, SUBSTITUTED not appended.
        #
        # `ack` is pre-computed by the caller because in prod this method runs inside the row lock,
        # where I/O is forbidden; the route makes both model calls outside it. Empty on every
        # failure path, and empty is the DESIGNED value: the ratified deterministic reply stands.
        #
        # ONLY OVER A DEAD END, checked against the same predicate the caller used, so a reply that
        # actually reported a change can never be replaced by a question about nothing.
        if ack and feedback_is_unactionable(fb):
            reply = ack
        return await self._commit_turn(
            {"turn": self.turn, "kind": "feedback", "message": message, "reply": reply}, regen_now=regen_now
        )

    async def apply_signal(self, signal_type: str, ref: Any, *, regen_now: bool = False) -> dict[str, Any]:
        """A gesture signal on a card/look (CD #200, cadence reworked CD #207 P0-B). positive
        -> affinity + saved; negative -> rejection; interest -> weak aggregate. `ref` is a
        look_id / item title / brand (or a dict of those), resolved against the feed.

        CD #207 P0-B: card-level signals ACCUMULATE, they do NOT regen per-tap (default
        `regen_now=False`). The weekly-drop model is: the feed lands, the user swipes through
        accumulating signals, and ALL signals shape the NEXT drop — a mid-session regen on
        every tap makes the feed feel unstable and wastes good picks. State (affinity / saved /
        rejection) still lands IMMEDIATELY; only the rebuild is deferred to a batch
        `regenerate()` (the drop). Only TYPED feedback (the deliberate nudge) regens on the
        spot. Pass `regen_now=True` to force an immediate rebuild (e.g. a per-signal test)."""
        if signal_type not in SIGNALS:
            raise ValueError(f"signal_type must be one of {SIGNALS}, got {signal_type!r}")
        await self.ensure_feed()
        self._last_feedback = None  # an intervening gesture closes the duplicate window (item 3)
        self.turn += 1
        _kind, terms, payload = self._resolve_card(ref)
        ref_label = _join(terms) or str(ref)

        # CASE (i), board #6 P1 — the ref matched NOTHING in the feed. Marcus's ruling, re-affirmed
        # by CD at board #10: record nothing, on ALL THREE signals.
        #
        # The old fallback echoed the raw ref into the ledger as if it were a taste term, so a
        # card string ("Levi&#39;s 501 Original Fit Jeans - Medium Stonewash - 32x3") became a
        # direction the feed generator was asked to steer by. An invented taste term is worse
        # than a lost gesture: it is unfalsifiable downstream and it compounds — two of them cross
        # PROMOTE_THRESHOLD into `rejected` and hard-kill a brand nobody rejected.
        #
        # The positive path was the worst of the three. It replied "Saved — more X like this" over
        # an EMPTY saved collection: the same lie as the negative's phantom suppression, but
        # nothing reads the saved shelf yet, so nobody caught it. This is also what the three
        # flags-on test_mart_surface failures were detecting all along.
        if payload is None:
            # R3 Pass C (C4): two different nothings. "No such card" is a miss; "that named several
            # cards equally" is an AMBIGUOUS ref, which used to silently resolve to whichever card
            # sat earliest in the feed. Both change no state, and the panel now says which.
            _amb = _kind == "ambiguous"
            miss = "That matched more than one card — tap the one you mean." if _amb else "I couldn't find that card."
            return await self._commit_turn(
                {
                    "turn": self.turn,
                    "kind": signal_type,
                    "ref": str(ref),
                    # HARNESS/DEBUG string, not coaching copy — this surfaces in the activity
                    # panel next to the existing utility replies, never on the voice path. The
                    # board's acceptance criterion requires it to be distinguishable from a real
                    # suppression, so it says what happened rather than papering over it.
                    # R4 Pass A (Problem 12): interest used to be the ONE signal silenced here,
                    # so a tap that resolved to nothing was indistinguishable from a tap that
                    # worked. Positive and negative always said which; now all three do.
                    "reply": miss,
                    "unresolved": True,
                    # Named separately so a report can count mis-targets that WOULD have happened,
                    # which is the measurement 19.5 had to be reconstructed by hand to get.
                    **({"ambiguous": True} if _amb else {}),
                },
                regen_now=False,
                dirties=False,  # nothing changed, so nothing to rebuild
            )

        if signal_type == "positive":
            # CD #229 cross-cut (2): a like ships BOTH halves — the BOOST (toward, so the feed
            # makes more-like-it) AND the REMOVAL (the item goes to the saved shelf and, via
            # `_terminal_excludes` reading `saved_collection`, leaves the feed churn so it isn't
            # re-suggested). Removal without the boost would just quiet the feed — backwards.
            # BOARD id 5 P0 — A REPEAT GESTURE MUST NOT MOVE THE LEDGER TWICE.
            #
            # INSIDE THE ROW LOCK, and that is load-bearing: the route's `_mutate` builds this Mart
            # from the freshly-locked blob and calls `apply_signal` inside the transaction, so this
            # reads post-lock state. Moving the check outside that lock re-opens the double-write.
            #
            # The terminal sets were ALREADY idempotent — `_add_saved` and `_add_disliked` both
            # test membership before appending, and `_add_disliked` returns True on a repeat
            # specifically so the reply stays honest. What was NEVER guarded is the SCORE writes,
            # which run before and around those calls.
            #
            # The client-side lock hid it: `MartScreen.reactionsByProductId` is plain `useState`,
            # so an app restart re-opened every card and a second tap landed a second W_GESTURE /
            # W_BRAND_DISLIKE. Against a three-tap suppression band that is a third of the way to
            # suppressing a brand the user disliked exactly once.
            #
            # DELIBERATELY NOT BUILT ON `_last_feedback`. That window is session-local and never
            # persisted, so in prod — where the Mart is rebuilt per request — it can never fire. A
            # guard that looks right and is dead in production is the failure this whole thread
            # keeps finding.
            repeat = self._is_saved(payload)
            # Emptied rather than wrapping twenty lines of commented scoring in an `if`, which
            # would re-indent code this change has no business touching.
            scored_terms = () if repeat else terms
            for t in scored_terms:
                self._bump(self.toward, t)
                # R3 Pass E §7 — a card gesture writes BOTH: the score delta AND the item action.
                # Gentle per tap (W_GESTURE), meaningful at 3, and it COMPOUNDS, which is the point:
                # three likes on one brand is a soft preference expressed through action.
                #
                # `brand_only` on the ITEM arm only (CD board id 28): an item's term IS its brand, so
                # an off-graph one must no-op rather than substring-match a lane. A LOOK arrives here
                # too, and its terms are `taste_lane` + `palette` — a lane is MEANT to resolve to
                # graph tags (CD #200), so it keeps the fallthrough.
                self._score(t, W_GESTURE, brand_only=_kind == "item")
            # R4 Pass D (D1) — the SECOND half of a like, and the dimension the positive path was
            # blind to (CD board id 21: "saving a pair of chelsea boots tells the system you like
            # the brand. It does not note that you respond to that kind of footwear").
            #
            # ITEMS ONLY, and outside the `terms` loop. A look reacts as a UNIT and its terms are
            # `taste_lane` + `palette`, neither of which is a garment; a look ALSO spans several
            # roles at once, so crediting its lane to one category would be inventing a signal the
            # gesture did not carry. Writing once per gesture rather than once per term also keeps
            # a two-term look from depositing a double-weight category it never named.
            if not repeat:
                if _kind == "item" and (_cat := payload.get("category")):
                    self._score(_cat, W_CATEGORY, category=True)
                self._add_saved(payload)
            # THE SAME REPLY EITHER WAY. The user tapped save and the item IS saved; saying
            # anything else would report a failure where none happened.
            reply = f"Saved — more {ref_label} like this." if terms else "Saved."
            return await self._commit_turn(
                {
                    "turn": self.turn,
                    "kind": "positive",
                    "ref": ref_label,
                    "reply": reply,
                    "card": _signal_card(payload),
                    # Present-only, following the ledger's serialization convention — a user who
                    # never double-taps writes a byte-identical turn.
                    **({"repeat": True} if repeat else {}),
                },
                regen_now=regen_now and not repeat,
                dirties=not repeat,  # nothing changed, so nothing to rebuild
            )
        if signal_type == "undo":
            # BOARD id 5 (c) / id 20 — TAKING A REACTION BACK.
            #
            # §1 of the score model says "no signal at any magnitude is irreversible"; until now
            # that was true of everything a user could SAY and of nothing they could TAP. A like or
            # a dislike was terminal in the literal sense — `_terminal_excludes` reads both shelves
            # to bar the item from every future drop — so a mis-tap removed a product from the feed
            # permanently with no way back.
            #
            # KEYED OFF THE TERMINAL SETS, NOT OFF THE FEED. `_resolve_card` already ran, but which
            # reaction to reverse is a question about STORED STATE, not about the current drop:
            # a liked item has left the feed by construction, so asking the feed what happened to
            # it would answer "nothing" for every item this can legitimately undo.
            was_saved, was_disliked = self._is_saved(payload), self._is_disliked(payload)
            if not (was_saved or was_disliked):
                return await self._commit_turn(
                    {
                        "turn": self.turn,
                        "kind": "undo",
                        "ref": ref_label,
                        # Honest rather than cheerful: an undo of something that was never reacted
                        # to changed nothing, and saying "undone" would be the same over-claim the
                        # reply buckets exist to prevent.
                        "reply": "There's nothing to undo on that one.",
                        "unresolved": True,
                    },
                    regen_now=False,
                    dirties=False,
                )
            if was_saved:
                # The exact inverse of the positive arm, in reverse order. APPROXIMATE UNDER
                # CLAMPING and that is CD's ruling (board id 11): `_score` floors negative
                # accumulation monotonically, so a score that was clamped on the way down does not
                # return to precisely where it started. Users cannot perceive the difference at the
                # floor, and the exact version means rebuilding scores from an event log — a
                # different and much larger project.
                for t in terms:
                    self._unbump(self.toward, t)
                    self._score(t, -W_GESTURE, brand_only=_kind == "item")
                if _kind == "item" and (_cat := payload.get("category")):
                    self._score(_cat, -W_CATEGORY, category=True)
                self._remove_saved(payload)
            else:
                for t in terms:
                    self._score(t, W_BRAND_DISLIKE, brand_only=True)
                self._remove_disliked(payload)
            return await self._commit_turn(
                {
                    "turn": self.turn,
                    "kind": "undo",
                    "ref": ref_label,
                    # NO REPLY, deliberately (board id 23). An undo is a UI TOGGLE — tap the thumb,
                    # tap it again to clear it — and a toggle that answers back is Eura narrating a
                    # button press. The ledger reversal is silent; the control flips and that is the
                    # whole feedback. Empty rather than absent so `_signal_response` keeps its shape.
                    "reply": "",
                    "card": _signal_card(payload),
                    # Which way it went, for the activity panel: "undo" alone cannot tell a
                    # restored like from a lifted dislike, and they read very differently.
                    "undid": "positive" if was_saved else "negative",
                },
                # DIRTIES, unlike the repeat guard. Something genuinely changed: the item is
                # eligible for the feed again, which is most of what the user was asking for.
                regen_now=regen_now,
            )
        if signal_type == "negative":
            # CD #229 D3: a gesture on a card is an ITEM dislike -> hard-exclude the EXACT item
            # (terminal, bypasses the window), and it NEVER touches the brand — killing a brand
            # off one tap is the 'said no to one Nike tee, never shown Nike again' failure. A look
            # reacts as a UNIT -> soft-demote its lane; an unresolved ref -> soft-demote the term.
            # Brand-level negatives come ONLY from explicit typed language (routed to `away`).
            #
            # Claim the suppression ONLY if it actually landed. An item can't be pinned without
            # BOTH a title and a source (`_std_id` is the exclusion key) — CASE (ii). That path
            # now records nothing too (CD's ruling, board #10): a title-only fallback key would
            # be a second identity scheme colliding with the Problem 8 source-normalization work
            # in Pass D, and case (ii) has never been observed firing. `_note_unpinnable` makes a
            # first occurrence visible instead of silent, which is what makes the ruling cheap to
            # revisit if it ever does.
            #
            # R3 Pass E §7/§9 changes ONE half of this and CD reconciled it explicitly: a card
            # dislike also writes to the BRAND SCORE. D3 still holds because D3 forbids a
            # brand-level BLOCK, and a score delta is not a block — the predicate is recomputed
            # from the live score on every drop and any positive lifts the brand straight back.
            #
            # R5 PASS E (36d) — THE ARITHMETIC IN THIS COMMENT WAS REWRITTEN, NOT DELETED, because
            # it is the D3 argument and a stale one is exactly what a future pass reads as a
            # ratified constraint. It used to say "one tap is -1 against a -8 drop threshold, so
            # eight independent dislikes are needed before a brand stops shipping". At
            # W_BRAND_DISLIKE it is THREE, by Marcus's ruling.
            #
            # D3 IS STILL SATISFIED AND MORE DELIBERATELY THAN BEFORE. It used to hold by accident
            # of the weight being small; it now holds by design of the band — Marcus ruled that 1-2
            # dislikes produce no visible suppression ("ranked lower but eligible"), so the "said no
            # to one Nike tee, never shown Nike again" failure is still structurally impossible. The
            # difference is that eight taps used to be the accidental cost of removal and three is
            # now the intended one.
            #
            # The integer `away` bucket is deliberately NOT written here: that bucket is the legacy
            # prompt channel, where a single tap would promote to a hard AVOID line at
            # PROMOTE_THRESHOLD=2.
            # The same repeat guard as the positive arm above — see that comment block for why
            # this must stay inside the row lock and why `_last_feedback` is the wrong mechanism.
            #
            # ITEM ARM ONLY, because it is the only arm with a terminal set to key on. A LOOK
            # dislike writes to `away` and records nothing that identifies the look, so there is
            # no membership question to ask; making it idempotent would mean inventing a new
            # persisted set, which is Item 2 (undo) territory, not this fix.
            repeat = _kind == "item" and self._is_disliked(payload)
            if repeat:
                # Byte-identical to the first tap's reply: the item IS excluded, which is exactly
                # what the user asked for and what `_add_disliked` already promises on a repeat.
                reply = "Got it — I won't show that one again."
            elif _kind == "item" and self._add_disliked(payload):
                for t in terms:
                    # `brand_only`: the comment above says this writes "the BRAND SCORE", and until
                    # CD board id 28 it silently did not — an off-graph brand fell through to a lane.
                    # Marcus's Magellan Outdoors chukka moved `tag:outdoor` a full point off one tap.
                    #
                    # `brand_only` is also what keeps W_BRAND_DISLIKE off the tag channel: the
                    # weight is a statement about a BRAND, and a term that resolves to a lane
                    # instead no-ops here rather than dialling a whole direction down by 2.7.
                    self._score(t, -W_BRAND_DISLIKE, brand_only=True)
                reply = "Got it — I won't show that one again."
            elif _kind == "item":
                self._note_unpinnable(payload)
                reply = "I couldn't find that card."
            else:
                # A LOOK reacts as a UNIT (CD #200) -> soft-demote its lane. This is the ONLY
                # surviving path into `away` from a gesture, and it is a lane, never a brand:
                # killing a brand off one tap is the "said no to one Nike tee, never shown Nike
                # again" failure (CD #229 D3).
                for t in terms:
                    self._bump(self.away, t)
                    # A look dislike deposits TWO terms — taste_lane and palette. `_score_targets`
                    # routes each on its own merits: the lane resolves to graph tags, the palette
                    # ("muted earthy tones") resolves to neither and stays a prompt-only term.
                    self._score(t, -W_GESTURE)
                reply = f"Got it, easing off {ref_label}." if terms else "Got it."
            return await self._commit_turn(
                {
                    "turn": self.turn,
                    "kind": "negative",
                    "ref": ref_label,
                    "reply": reply,
                    "card": _signal_card(payload),
                    **({"repeat": True} if repeat else {}),
                },
                regen_now=regen_now and not repeat,
                dirties=not repeat,  # nothing changed, so nothing to rebuild
            )
        # interest — passive, accumulate only, NO regen (CD #200: weakest signal). CD #207
        # P1-B: a tap signals the GARMENT CATEGORY (overcoat/outerwear), not the retailer —
        # the source is the least useful dimension. An item carries its category; a look
        # reacts as a UNIT (its taste_lane). Fall back to the resolved terms if no category.
        interest_terms = terms
        used_category = _kind == "item" and bool(payload.get("category"))
        if _kind == "item":
            # R4 Pass D (D3). An ITEM tap carries exactly one thing — its garment category — so a
            # card that has none records NOTHING. CD board id 23: "interest on a brandless card is
            # a no-op, not a brand signal."
            #
            # THE COUNT HAS TO GO TOO, not just the score write. Removing only the score left the
            # `_bump` below writing the BRAND into `self.interest`, and at INTEREST_THRESHOLD that
            # count is projected into `mart_signals["toward"]` and `effective_profile
            # ["preferences"]` — so the brand signal P1-B forbids simply arrived through the count
            # channel instead of the score one. MEASURED before this: three taps on a brandless
            # card produced `toward: ['New Balance']` with an empty score ledger, which is the
            # ruling defeated while appearing to be honoured.
            interest_terms = [str(payload["category"])] if used_category else []
        for t in interest_terms:
            self._bump(self.interest, t)
            # R3 Pass E: W_INTEREST (+0.5), so two taps ≈ one like — the equivalence CD asked for,
            # reached by accumulation rather than by a threshold gate.
            #
            # R4 Pass D (D3) FIXES THIS WRITE IN BOTH DIRECTIONS. It was miswired twice, and each
            # half did the opposite of the policy it cited.
            #
            #   THE CATEGORY WRITE WAS DEAD. It routed through `_score_targets`, and MEASURED, all
            #   15 of `need_generator._CATEGORY_TERMS` resolve to no brand slug and no taste tag —
            #   so every category tap in the product's history logged "resolved to no brand slug
            #   and no taste tag — dropped". The comment above it described a contested ruling; the
            #   line under it had never written anything at all. It now takes the `cat` channel D1
            #   built, which is what a garment category always needed.
            #
            #   THE FALLBACK WROTE TO THE BRAND, which is exactly what CD #207 P1-B forbids ("a tap
            #   signals the GARMENT CATEGORY, not the retailer"). So the one case that reached the
            #   ledger reached the wrong channel: an item with no category deposited +0.5 on its
            #   BRAND. That whole case is now dropped upstream — see the `interest_terms` guard —
            #   so by the time this loop runs, an ITEM term is always a category.
            #
            # A LOOK still routes through `_score_targets`: its terms are `taste_lane` + `palette`,
            # a lane is MEANT to resolve to graph tags (CD #200), and that half was never broken.
            self._score(t, W_INTEREST, category=_kind == "item")
        # R4 Pass A (Problem 12). This was a literal empty string, so an interest tap rendered in a
        # client as a tap that did nothing — the say-which-zero-it-is class the design log has
        # ratified four times, on the one signal where the user gets no other feedback (interest
        # accumulates and deliberately does NOT regen, so there is no visible feed change either).
        #
        # The copy has to be honest about the weakness: a tap is not a like, it nudges the NEXT
        # drop rather than this one. HARNESS/ACTIVITY-PANEL REGISTER, matching the utility voice of
        # the positive and negative replies beside it — this string must never be reused as a spoken
        # acknowledgment on the voice path, where the register is coaching, not utility.
        noted = _join(interest_terms)
        turn = {
            "turn": self.turn,
            "kind": "interest",
            "ref": _join(interest_terms) or ref_label,
            "reply": f"Noted — more {noted} in the next drop." if noted else "Noted.",
            "card": _signal_card(payload),
            "changed": self.state_view(),
            "regenerated": False,
        }
        self.history.append(turn)
        return turn

    async def commit_drop(
        self, *, reply: str = "Here's your refreshed feed.", exclude: set[tuple[str, str]] | None = None
    ) -> dict[str, Any]:
        """The BATCH regen (CD #207 P0-B): fire ONE rebuild that folds in all the card
        signals accumulated since the last drop, and return a turn carrying the delta. This
        is the 'weekly drop' / 'finished shaping' trigger — the separate regen call that
        replaces the per-tap regen. A no-op-cheap fast path when nothing is dirty (the feed
        is already current) still returns an honest empty delta against itself."""
        await self.ensure_feed()  # make sure there's a v0 to diff against
        self._last_feedback = None  # the user has seen a new drop — repeating themselves is meant (item 3)
        self.turn += 1
        v0 = self.feed
        # THE POSITIVE LEVER (board id 26, ruling (iii)). A weekly drop normally re-plans its
        # shape freely — `hold_shape` exists for a nudge-triggered regen inside one comment, and
        # this path deliberately did not use it. A vague positive is the one case where holding is
        # what the user asked for: they liked this drop and named nothing, so the honest reading is
        # "more like that", and the SHAPE is the only thing "that" can mean without inventing terms.
        #
        # NOT option (ii): boosting the drop's brands would manufacture an endorsement of eight
        # specific labels out of "I love this", which is the conservative-extraction rule's whole
        # concern.
        hold = self.drop_sentiment == "positive"
        await self.regenerate(exclude=exclude, hold_shape=hold)
        # SPENT AFTER THE REBUILD, NOT BEFORE — and the order is the whole mechanism, not a detail.
        #
        # Clearing first (my original) killed the negative lever outright: `regenerate` builds its
        # profile from `effective_profile()`, which is where `drop_missed` is set FROM this field,
        # so the generator was handed a cleared verdict every time and `_variety_directive` never
        # fired. The positive lever survived only because `hold` is captured into a local above.
        #
        # My own test missed it by asserting on `effective_profile()` directly after the feedback
        # turn rather than through `commit_drop` — the harness-vs-production gap this codebase has
        # been bitten by repeatedly. `test_a_negative_actually_reaches_the_generator` now asserts on
        # what the regen is HANDED.
        #
        # Left set if the rebuild raises, deliberately: the verdict is about a drop that is still
        # on screen, so a failed rebuild should retry with it rather than swallow it.
        self.drop_sentiment = ""
        turn = {
            "turn": self.turn,
            "kind": "drop",
            "reply": reply,
            "changed": self.state_view(),
            "delta": feed_delta(v0, self.feed),
            "feed": self.feed,
            "regenerated": True,
        }
        self.history.append(turn)
        return turn

    # -- saved collection ---------------------------------------------------

    def _add_saved(self, payload: dict[str, Any]) -> None:
        k = _saved_key(payload)
        if k != ("", "") and all(_saved_key(s) != k for s in self.saved_collection):
            self.saved_collection.append(payload)

    def _is_saved(self, payload: dict[str, Any]) -> bool:
        """Is this exact card already on the saved shelf? The read half of `_add_saved`.

        KEYED WITH `_saved_key`, THE SAME FUNCTION THAT PUT IT THERE. `_std_id` is a DIFFERENT
        normalizer (`product_identity`) and using it here would ask the question about one
        keyspace and answer it from another — a miss that reads as "not saved yet" and lets the
        double-write straight through. One set, one key; see `_is_disliked` for the other pair."""
        k = _saved_key(payload)
        return k != ("", "") and any(_saved_key(s) == k for s in self.saved_collection)

    def _is_disliked(self, payload: dict[str, Any]) -> bool:
        """Is this exact item already a terminal exclude? The read half of `_add_disliked`.

        Keyed with `_std_id`, which is what `disliked_items` stores — the same one-set-one-key
        rule as `_is_saved`, and deliberately NOT unified with it: they are two different
        normalizers today, and collapsing them would be a third identity scheme, which is the
        mis-target class board #6/#12 already cost us twice."""
        k = _std_id(payload)
        return bool(k[0] and k[1]) and [k[0], k[1]] in self.disliked_items

    def remove_saved(self, ref: Any) -> bool:
        """Manual remove / fulfilled (bought) / delisted — items leave the saved
        collection (CD #200). Returns True if something was removed."""
        kl = _match_key(ref.get("title") if isinstance(ref, dict) else ref)
        before = len(self.saved_collection)

        def _hit(s: dict[str, Any]) -> bool:
            # substring-forgiving, consistent with _resolve_card (a partial ref matches) — and
            # entity-normalized on both sides for the same reason (board #12): removing a saved
            # item by an encoded ref failed identically to resolving a card by one.
            fields = [_match_key(s.get("title")), _match_key(s.get("name")), _match_key(s.get("brand"))]
            return bool(kl) and any(f and (kl in f or f in kl) for f in fields)

        self.saved_collection = [s for s in self.saved_collection if not _hit(s)]
        return len(self.saved_collection) < before

    # -- internals ----------------------------------------------------------

    def _add_hard_rejection(self, term: str) -> None:
        # Cleaned on the same choke point as the counted buckets (board #6 P1) — hard_rejections
        # is a list, not a dict, but it is still a ledger the search rerank reads.
        t = _clean_term(term)
        if t and t.lower() not in {r.lower() for r in self.hard_rejections}:
            self.hard_rejections.append(t)

    def _note_unpinnable(self, payload: dict[str, Any]) -> None:
        """Record that a resolvable item could NOT be keyed for exclusion — board #6 P1 case (ii).

        The ruling is "record nothing", taken because case (ii) has never been observed: zero of
        188 standalone item keys on disk were missing a title or a source. But that count came
        from smoke logs, not the Phase 1 runs, so the evidence is thinner than it read — and this
        is the difference between a ruling we can revisit and a gesture that vanishes without
        trace. Counter + warning, so a FIRST occurrence surfaces.

        Deliberately not a ledger write: it must not influence the feed."""
        self.unpinnable_gestures += 1
        logger.warning(
            "mart: gesture on a resolvable item that cannot be keyed for exclusion "
            "(title=%r source=%r) — recorded nothing, board #6 P1 case (ii), count=%d",
            (payload or {}).get("title"),
            (payload or {}).get("source"),
            self.unpinnable_gestures,
        )

    def _demote_key(self, payload: dict[str, Any]) -> tuple[str, str]:
        """The `(brand, garment)` a disliked item implies — C5's variant-aware demote key.

        BOTH FIELDS ARE ITEM-INTRINSIC, and that is the whole design constraint. `garment` is
        computed from `canonical_garment(title)` HERE, deliberately NOT read off `payload["garment"]`
        — a blend feed entry carries a `garment` field, and since C2 that field may hold the
        `cat:<need.category>` fallback. `category` is the label of whichever NEED retrieved the
        item, so it can differ for the same product next drop. Keying on it would make the demote
        key fail to match ITSELF across drops — 19.3's cross-path identity instability re-entering
        through the one mechanism whose entire purpose is persistence.

        A title does not change across drops, so this key is stable. An item whose title carries no
        garment noun yields `(brand, "")`, which matches nothing: a no-op you can count, rather than
        a silent mismatch you cannot."""
        from services.mart.garment_vocab import canonical_garment

        return (
            normalize_key(payload.get("brand")),
            canonical_garment(str(payload.get("title") or "")),
        )

    def _add_disliked(self, payload: dict[str, Any]) -> bool:
        """Record a gesture-disliked item as a TERMINAL exclude (CD #229 D3) — the exact
        (title, source), never the brand. No-op if the ref can't be pinned to a concrete item.

        Returns whether the exclusion is IN FORCE — True when it landed now OR was already
        recorded (a second tap on the same card is still an honest "won't show that again"),
        False only when the ref has no complete (title, source) key, so the caller must not
        claim a suppression. The already-recorded case must NOT report False: routing a
        repeat tap into the away fallback would leak brand-level demotion out of two gestures
        on ONE card, which is exactly the D3 failure."""
        k = _std_id(payload)
        if not (k[0] and k[1]):
            return False
        if [k[0], k[1]] not in self.disliked_items:
            self.disliked_items.append([k[0], k[1]])
        # R3 Pass C (C5): the variant-aware demote key, in its OWN bucket. `disliked_items` rows are
        # persisted and guarded by `len(x) == 2` in both `_terminal_excludes` and `state_view`, so
        # widening them would break a hydrated ledger; a separate list hydrates to [] on a legacy
        # blob with no migration, exactly as `drops_shown` does.
        brand, garment = self._demote_key(payload)
        if brand and garment and [brand, garment] not in self.disliked_keys:
            self.disliked_keys.append([brand, garment])
        return True

    async def _commit_turn(self, turn: dict[str, Any], *, regen_now: bool, dirties: bool = True) -> dict[str, Any]:
        """Shared tail for the regen-triggering signals (feedback/positive/negative):
        record what changed, mark dirty, and (harness) regen immediately with a delta.
        regen_now=False mirrors prod cadence (#182) — the feed dirties; the next drop
        rebuilds it.

        `dirties=False` records the turn WITHOUT arming the next rebuild — for a gesture that
        changed no state (board #6 P1 case (i)). `regen_now=False` alone is not enough: it only
        defers the rebuild, so a no-op gesture would still make the next drop regenerate, burning
        a SerpAPI pull and advancing the no-repeat window on the strength of nothing."""
        turn["changed"] = self.state_view()
        if dirties:
            self.dirty = True
        if regen_now:
            v0 = self.feed
            # R4 Pass B (Issue 2): a regen triggered BY A TURN is a nudge, so it holds the drop's
            # category shape. `commit_drop` — the weekly drop — calls `regenerate()` directly and
            # is deliberately NOT held: shape is meant to evolve across drops, just not inside one
            # comment. Keyed on the turn kind rather than on `regen_now`, because a gesture with
            # `regen_now=True` (the per-signal test path) is equally a nudge.
            await self.regenerate(hold_shape=True)
            turn["delta"] = feed_delta(v0, self.feed)
            turn["feed"] = self.feed
            turn["regenerated"] = True
        else:
            turn["regenerated"] = False
        self.history.append(turn)
        return turn
