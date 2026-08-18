"""OCCASION FLOORS — what the room REQUIRES, worked out without looking at the outfit.

Board #581 specced this, #582 objected to the keying, #585 replaced the founder table with
generation, #591 bounded the ask trigger. The defect it exists to kill, in one line from the
diagnostic at #580: THE READ graded biz_casul against "interviews WHERE A SUIT IS NOT EXPLICITLY
EXPECTED" — it defined the occasion down until the outfit cleared it, then judged the outfit
against that. The floor was derived from the outfit and then used on the outfit.

THE INVARIANT (#581 §1), and it is the acceptance test for this whole module:

    THE FLOOR MUST BE COMPUTABLE WITHOUT SEEING THE PHOTO.

Everything here is pure. No image, no garment list, no model call — resolution takes an occasion
string and returns a floor. If a change to this file cannot be tested with no image in hand, it has
not implemented the spec.

WHY GENERATED AND NOT AUTHORED (#585). Eura already knows a black tie wedding needs a tuxedo — the
kango diagnostic showed THE READ naming the outfit's true habitat ("nightlife, luxury retail,
editorial settings") and passing it for a corporate office in the same response. She knows; she was
just computing the floor while looking at the clothes. The fix is ISOLATION, not AUTHORSHIP. A
founder table of "black tie needs a tuxedo" would also fail the anti-ChatGPT gate by construction:
any row a base model gets right buys nothing.

So the override file carries ONLY the rows where generic knowledge is WRONG — a tech interview
where a full suit actively reads wrong, modern funeral norms a base model renders a decade stale.
Empty at v1, and it grows from observation once the corpus has rows to review, which is why
persistence had to land first.

TWO TIERS (#582, adopted at #585 with the tiers inverted):
    override row first  ->  founder judgment, where the base model is wrong
    generated floor     ->  the trunk
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# Ordered LEAST to MOST formal. The order is load-bearing: "do the plausible floors span more than
# one bucket" is a distance question, and the ask trigger at #591 is computed from it.
#
# WIDENED from ("formal", "business_casual", "casual") because the old set could not express the
# bank interview at all — it sat between business_casual and formal, and with nowhere to put it the
# model free-formed the bar. business_formal is the bucket that case needed.
FLOOR_BUCKETS: tuple[str, ...] = ("casual", "business_casual", "business_formal", "formal")
_BUCKET_INDEX = {b: i for i, b in enumerate(FLOOR_BUCKETS)}

# ---------------------------------------------------------------------------
# WHERE A FLOOR IS ALLOWED TO FIRE AT ALL (board #593, Marcus's ruling).
#
# THE PRINCIPLE: FLOORS BELONG TO ROOMS WITH A CODE, NOT ROOMS WITH A CONVENTION.
# Black tie, business formal, funerals, conservative interviews have explicit, externally enforced
# expectations — a third party judges you against a known standard. That is a CODE, and a floor is
# the right instrument for it. Gallery openings, nights out, dinner dates and casual offices have
# CONVENTION only. Nobody is checking, and a floor is the wrong instrument for a room with no
# checker.
#
# WHAT FORCED IT. The first build failed a pre-registered control: step 1 decided "a gallery
# opening" requires a collared shirt, kango_fit has none, and every step downstream then worked
# perfectly against a wrong bar. The mechanism was fine; the floor was wrong.
#
# AND THE OVERRIDE FILE IS THE WRONG TOOL FOR IT, which corrects #585: that file fixes SPECIFIC
# wrongness, and this is CATEGORICAL. We would have patched gallery opening, then art fair, then
# house party, then rooftop birthday, forever — the model does not have one bad row, it has a bad
# instinct about an entire class of rooms, and a per-row file cannot fix that shape of error. It
# would look like it was working until the next creative room nobody enumerated.
#
# MARCUS'S TEST, worth keeping for the next time this comes up: IF A FLOOR WOULD HAVE TO DIFFER BY
# CITY, VENUE OR SCENE TO BE RIGHT, IT IS NOT A FLOOR. "A gallery opening" honestly spans a Denver
# storefront and a Chelsea opening, so no requirement holds across the range and req=[] is the
# CORRECT output rather than a lenient compromise. A bank interview does not vary that way — a tie
# is expected in Denver, London and Singapore alike — and that invariance is what makes it a floor.
#
# ACCEPTED COSTS, named at #593 so nobody rediscovers them: the business_casual family stays as
# broken as it is today (declining to fix, not regressing), and rule 10's work-occasion ask stays
# at 0/4 because "the office" resolves below this line. Both revisit once persistence has produced
# rows to look at.
FLOOR_FIRES_AT = "business_formal"
_FLOOR_FIRES_AT_INDEX = _BUCKET_INDEX[FLOOR_FIRES_AT]


def fires(bucket: str) -> bool:
    """Is this a room with a CODE — one a floor is allowed to judge?"""
    return _BUCKET_INDEX.get(bucket, -1) >= _FLOOR_FIRES_AT_INDEX


_OVERRIDES_PATH = Path(__file__).resolve().parents[1] / "fashion/data/occasion_floors.jsonl"


@dataclass
class FloorSpec:
    """What ONE bucket demands. Generated or overridden — the consumers cannot tell, on purpose."""

    bucket: str
    required: list[str] = field(default_factory=list)
    disqualifying: list[str] = field(default_factory=list)
    # WHICH REQUIREMENTS CANNOT BE MET BY ADDING (board #3 follow-up, the funeral case). A SUBSET of
    # `required`, verbatim. "A tie" can go on over what he is already wearing; "dark tailoring" and
    # "dress shoes" cannot — something is already in that slot and has to come off first. Before this
    # existed is_replacement had to GUESS the difference from whether anything at all was satisfied,
    # which held for a total miss and broke on every partially-right outfit. Empty is the safe
    # default and reproduces the old behaviour exactly, so a step-1 response without the key, an
    # override row without it, and every existing test all degrade to today.
    replaces: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "bucket": self.bucket,
            "required": list(self.required),
            "disqualifying": list(self.disqualifying),
            "replaces": list(self.replaces),
        }


@dataclass
class OccasionFloor:
    """The resolution of one occasion string. `plausible` holds one spec per bucket the occasion
    could reasonably mean — usually one, more when the string genuinely does not pin it down."""

    occasion: str
    plausible: list[FloorSpec] = field(default_factory=list)
    source: str = "generated"  # generated | override | unresolved
    hinges_on: str = ""  # what would resolve the ambiguity, when there is any

    @property
    def resolved(self) -> FloorSpec | None:
        """The single floor, when the occasion names one. None when it spans buckets."""
        return self.plausible[0] if len(self.plausible) == 1 else None

    @property
    def spans_buckets(self) -> bool:
        return len({s.bucket for s in self.plausible}) > 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "occasion": self.occasion,
            "source": self.source,
            "hinges_on": self.hinges_on,
            "plausible": [s.to_dict() for s in self.plausible],
        }


# ---------------------------------------------------------------------------
# The override file — founder judgment, only where the base model is wrong
# ---------------------------------------------------------------------------
def _normalise(occasion: str) -> str:
    """Match on meaning-ish, not punctuation. 'A Job Interview at a Bank!' == 'job interview at a
    bank'. Deliberately dumb: the model handles the tail, this only has to catch the rows a founder
    deliberately wrote down."""
    return re.sub(r"[^a-z0-9 ]+", " ", (occasion or "").lower()).strip()


def _load_overrides() -> list[dict[str, Any]]:
    if not _OVERRIDES_PATH.exists():
        return []
    rows = []
    for line in _OVERRIDES_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("//"):
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue  # a malformed row must not take down the floor for every occasion
    return rows


def find_override(occasion: str) -> OccasionFloor | None:
    """An authored row for this occasion, if one exists. Empty file at v1 -> always None, which is
    the real v1 path: generation is the trunk and this is the exception list."""
    want = _normalise(occasion)
    if not want:
        return None
    for row in _load_overrides():
        keys = [_normalise(k) for k in ([row.get("occasion")] + list(row.get("aliases") or []))]
        if want in [k for k in keys if k]:
            specs = [
                FloorSpec(
                    bucket=s.get("bucket", "casual"),
                    required=list(s.get("required") or []),
                    disqualifying=list(s.get("disqualifying") or []),
                    replaces=list(s.get("replaces") or []),
                )
                for s in (row.get("plausible") or [])
            ]
            if specs:
                return OccasionFloor(
                    occasion=occasion,
                    plausible=specs,
                    source="override",
                    hinges_on=str(row.get("hinges_on") or ""),
                )
    return None


# ---------------------------------------------------------------------------
# STEP 3's arithmetic — what the checklist means, once it comes back
# ---------------------------------------------------------------------------
@dataclass
class FloorCheck:
    """One bucket's requirements, checked against what was observed."""

    bucket: str
    satisfied: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    disqualifiers_present: list[str] = field(default_factory=list)

    @property
    def passes(self) -> bool:
        return not self.missing and not self.disqualifiers_present


def _norm_req(text: str) -> str:
    """Requirement text, flattened for comparison. Step 3 is told to quote requirements VERBATIM
    into satisfied/missing, so this only has to survive case and whitespace drift, not paraphrase."""
    return " ".join((text or "").lower().split()).strip(" .,;:")


def is_replacement(check: FloorCheck, spec: FloorSpec | None = None) -> bool:
    """Does fixing this mean CHANGING the outfit, or ADDING to it? (board #579 §4 / #582)

    THE DISTINCTION CD REACHED FOR AND THE DATA CONFIRMED. Every `off` we have ever observed came
    with a bridge — 8 of 8, including gym clothes at a black tie wedding — so "off means nothing
    bridges it" describes a state that barely exists, and forcing borderline whenever a bridge is
    present would have deleted the veto entirely. The real difference is not whether a fix exists,
    it is WHAT KIND:

        a DISQUALIFIER must be REMOVED             -> replacement, the outfit does not survive -> off
        a missing REQUIREMENT that REPLACES a slot -> replacement, ditto                       -> off
        a missing REQUIREMENT that can be ADDED    -> addition, the outfit survives      -> borderline

    THE MIDDLE CLAUSE IS NEW, AND IT IS THE FUNERAL CASE. Audit photo 8 — a jacket and cargo
    trousers at a funeral service — came back `almost`, and Marcus's note was "it should just say
    this is not appropriate for a funeral service, period". The question below was always the right
    one; what it lacked was any data to answer it with, so it used a proxy: did the outfit satisfy
    NOTHING. That proxy is exactly right for a total miss and wrong the moment the outfit is
    PARTIALLY right — the jacket satisfied "a jacket", so the zero-satisfied clause never fired, and
    the veto then rode entirely on whether the generated floor happened to enumerate cargo trousers
    as disqualifying. A veto that depends on an enumeration being complete is the per-row fix this
    module's own header (see FLOOR_FIRES_AT) argues against.

    So the floor now DECLARES which requirements replace rather than add, at generation time, from
    the occasion alone. `spec` omitted or with an empty `replaces` reproduces the old behaviour
    exactly.

    The zero-satisfied clause stays: black_tank at a black tie wedding has no disqualifier and
    satisfies nothing either, and calling that an "addition" would be describing a complete change
    of clothes as putting a jacket on.

    Deterministic, and it reads the structured floor rather than parsing the bridge TEXT — a
    model-labelled field would drift the way `off` drifted, and string-matching a free-text bridge
    against a garment list is the brittle parse CD wanted avoided. The comparison here is against
    the floor's OWN requirement strings, which step 3 is instructed to quote verbatim — not against
    free text and not against a garment vocabulary.
    """
    if check.disqualifiers_present:
        return True
    replaces = {_norm_req(r) for r in (spec.replaces if spec else [])}
    replaces.discard("")
    if replaces and any(_norm_req(m) in replaces for m in check.missing):
        return True
    return not check.satisfied and bool(check.missing)


def should_ask(floor: OccasionFloor, checks: list[FloorCheck]) -> bool:
    """Is the answer actually WAITING on a question? (board #591 §2)

    BOTH conditions, and the second is what keeps Eura from becoming an interrogator:
      (a) the plausible floors span MORE THAN ONE BUCKET, and
      (b) the outfit's verdict DIFFERS across those buckets.

    "cannot resolve" alone is far too loose. "A night out" is under-specified too, and if every
    vague occasion fired a question we would break probe-before-prescribe — which is ratified as
    THE ONE EXCEPTION to act-first, not a default. The office with no occupation on file spans
    business_casual to business_formal AND biz_casul clears one while failing the other, so the
    answer genuinely hangs on it. A night out spans nothing that changes this outfit's fate.

    Computed from structured data, so the trigger is gradeable — a property of the resolution, not
    a judgement about how ambiguous a string feels.
    """
    if not floor.spans_buckets:
        return False
    verdicts = {c.passes for c in checks}
    return len(verdicts) > 1


def worst_check(checks: list[FloorCheck]) -> FloorCheck | None:
    """The most formal bucket's check — the bar that has to be cleared when we are not asking.

    Most formal rather than most lenient on purpose: with the ask trigger already handling the case
    where the answer differs, a remaining span means the verdict is the same either way, and taking
    the stricter reading is the safe direction for a floor.
    """
    if not checks:
        return None
    return max(checks, key=lambda c: _BUCKET_INDEX.get(c.bucket, 0))
