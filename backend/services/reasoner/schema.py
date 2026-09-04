"""Reasoning Multiplexer v1 — the VerdictArtifact dataclasses (FROZEN schema v1.0).

A 1:1 mirror of planning/REASONING_MULTIPLEXER_SCHEMA.md (board #347 -> #348 RATIFIED). The
schema is FROZEN — these types are the contract. Section numbers below reference that doc.

Everything is a plain dataclass of JSON-native values (str / int / float / bool / None / list /
dict) so `to_dict()` round-trips through `json.dumps` and Postgres JSONB with no custom encoder,
and the offline harness reads fields off the persisted dict directly (never parses prose).
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import Any, Literal

# Enum aliases — documentation + the values validated at the join / persistence boundary.
Endpoint = Literal["outfit_photo", "taste_fit"]
SubjectType = Literal["worn_outfit", "product_record", "described"]
Provenance = Literal["camera", "mms_photo", "product_library", "user_described"]
Role = Literal["top", "bottom", "outerwear", "footwear", "headwear", "accessory", "full_body"]
MatchBasis = Literal["bought", "seen", "heard", "none"]
ReadConfidence = Literal["high", "medium", "low"]
MechanicStatus = Literal["working", "minor", "broken"]
Mechanic = Literal["proportion", "color", "fit", "layering", "occasion"]
Severity = Literal["minor", "major"]
Disposition = Literal["yes", "almost", "no", "probe"]  # +V2: an open question outranks a verdict
# The SITUATION signal (board #435 §5): occasion-fit is a SEPARATE read from the garment verdict.
#   on         = right for the stated occasion.
#   borderline = a good outfit that reads a notch off for the occasion — BRIDGEABLE (-> almost + bridge).
#   off         = genuinely wrong for the occasion, not bridgeable (-> no). Marcus keeps "no" for this.
OccasionFit = Literal["on", "borderline", "off", "conditional"]
FloorResolved = Literal["pass", "fail"]
Aligned = Literal["on_lane", "adjacent", "off_lane"]
FixSource = Literal["substitute_from_closet", "gap"]
# Cluster R (#377 §2) — the reject-versus-steer gate, three branches by design:
#   direct = B's occasion_floor resolved "fail". Taste-blind, B OWNS it, fires regardless of taste.
#   steer  = floor passes AND there is an EXECUTION problem inside the outfit he chose. C owns it.
#   agree  = floor passes AND it executes. Neither reject nor steer — and this branch is the whole
#            point of there being three: agreement has to be a real answer she can reach, not the
#            absence of an objection.
#
# MARCUS RULED (#522), and this SUPERSEDES #377's original wording of branch 2: a TASTE DIVERGENCE IS
# NOT A STEER. #377 defined steer as "C finds a taste divergence worth steering on"; the product rule
# is that Eura NEVER redirects someone back toward their lane. He can wear what he wants. Taste tells
# her HOW to coach, not WHETHER the choice is allowed — same outfit, two profiles, different advice
# and identical acceptance. So an off-lane outfit that EXECUTES is "agree", and the departure is
# acknowledged through `recognition` — which names the ACTUAL garments and the ACTUAL lane they
# depart from (fit-5, #551) — never through a fix. Steer is reserved for execution problems
# INSIDE what he already picked.
Register = Literal["direct", "steer", "agree"]
PhrasingTier = Literal["reference", "hedge", "suggest"]
#: K12 adds "fit_read" -- the focused fit call, a third parallel vision phase. Additive: every
#: persisted artifact predating it carries no such run and parses unchanged.
PhaseName = Literal["perception", "verdict", "situation", "fit", "fit_read"]
PhaseScope = Literal["mechanics", "taste", "brand"]


# ---------------------------------------------------------------------------
# §3 SUBJECT BLOCK (input-agnostic)
# ---------------------------------------------------------------------------
@dataclass
class ClosetMatch:
    item_id: str | None
    confidence: float  # 0.0-1.0, passed THROUGH to C's phrasing discipline
    match_basis: MatchBasis
    #: WHAT THE ITEM ACTUALLY IS, for the prompt to render. Optional so every existing
    #: construction site keeps working, but it is the difference between telling the fit stage
    #: "matches_garment=top" and telling it which top: without a name the model is handed an
    #: opaque id and an assertion about it, and has no way to notice the assertion is wrong.
    #: Defence in depth behind the role gate in `retriever._best_match`.
    name: str | None = None


@dataclass
class GarmentRef:
    role: Role
    description: str
    colors: list[str] = field(default_factory=list)
    closet_match: ClosetMatch | None = None


@dataclass
class RawRef:
    image_url: str | None = None
    product_id: str | None = None


@dataclass
class SubjectBlock:
    subject_type: SubjectType
    provenance: Provenance
    garments: list[GarmentRef] = field(default_factory=list)
    occasion: str | None = None  # drives occasion_floor resolution when stated
    weather: str | None = None  # feeds the situation layer (board #435 §5 / P2.1); None = not known
    utterance: str | None = None
    raw_ref: RawRef = field(default_factory=RawRef)
    # (e) board #476 item 4: recent USER turns handed to the SITUATION layer only, so "a night out"
    # plus "we're going to that rooftop place" resolves without re-asking. SITUATION-ONLY by design —
    # never reaches B (VERDICT_INPUTS_V1 is unchanged) and never reaches C. Optional with a default,
    # so every persisted pre-(e) artifact still parses.
    situational_context: list[str] = field(default_factory=list)
    # Board #530 item 3: the SETTING facts Eura already knows about him, so THE ROOM can use what he
    # told her in a previous session instead of asking again. SITUATION-ONLY, same as the field
    # above — never reaches B or C.
    #
    # An ALLOWLIST, never the whole known_facts blob. known_facts also carries name, pronouns,
    # relationship_status and body_notes: none of those bear on whether an outfit suits a ROOM, and
    # body_notes in particular is about his body, which the reasoner is forbidden to judge. Passing
    # the blob would widen the diet by accident every time distillation learns a new key.
    setting_facts: dict[str, str] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# §4 PHASE A — PERCEPTION (taste-blind). No valuation, no taste.
# ---------------------------------------------------------------------------
@dataclass
class PerceptionGarment:
    role: Role
    description: str
    colors: list[str] = field(default_factory=list)
    # P10 (2026-08-12). A colour LIST cannot say how the colours SIT. "black upper, white sole and
    # laces" and "white with black trim" are both ["black","white"], and they are different shoes.
    # The audit's complaint — black-and-white sneakers read as white, a white/black/green graphic
    # sock read as "green socks with pattern" — is the list flattening an arrangement, not the model
    # failing to look. `pattern` is the same argument for prints: "patterned" is not a pattern.
    # BOTH DEFAULTED, so every artifact persisted before today parses unchanged.
    colorway: str = ""
    pattern: str | None = None
    fit_descriptors: list[str] = field(default_factory=list)
    material: str | None = None


@dataclass
class Framing:
    read_confidence: ReadConfidence
    occluded: list[str] = field(default_factory=list)
    full_body_visible: bool = False


@dataclass
class Subjects:
    """P9 (2026-08-12): HOW MANY PEOPLE, AND WHICH ONE THIS READ IS ABOUT.

    Photo 9 of the audit has two people in frame. OBSERVATION described one, THE READ described the
    other, THE ROOM used the first, THE TASTE the second, and coaching blended them into a composite
    of neither — an outfit nobody was wearing, reasoned about by four stages as though it existed.

    ONE FIELD, NOT A SUBJECT ARRAY. Emitting every person's garments would double the payload on the
    merged OBSERVATION+ROOM call, which is the call the coaching response waits on, and every stage
    downstream would then need a subject index to know which list it was reading. The cheaper and
    more honest shape is: the perception stage PICKS, records that it picked, and says how — so the
    single-subject contract every later stage already assumes stays true, and the ambiguity is
    visible to coaching instead of silently resolved four different ways.
    """

    count: int = 1
    reading: str = ""  # "" when count <= 1; otherwise which subject was read, and how it was chosen
    # A8 (Phase E) — IS THE SUBJECT THE USER, OR SOMEONE HE IS SHOWING HER?
    #
    # F11: five of five third-party photos were accepted as the user and none asked whose photo
    # it was. `_subject_lines` is the only thing that could have asked and it gates on
    # `count >= 2`, so a single-subject celebrity shot has count 1 and CANNOT fire it. The
    # mechanism is not a threshold -- there was no provenance concept at all, so a photo of
    # someone else was structurally indistinguishable from a photo of him.
    #
    # A SCALAR, keeping the one-field design the docstring above argues for. Values:
    #
    #   "self"       a selfie, a mirror shot, a phone visible in hand, arm's-length framing
    #   "third_party" editorial, candid, full-body from a distance, a screenshot of a person
    #   "unknown"    the honest default and the one that must not trigger an ask
    #
    # UNKNOWN IS THE DEFAULT AND IT IS LOAD-BEARING. Marcus ruled the ask must be gated on
    # provenance rather than on count, precisely so it does not fire on every ordinary rate-me
    # photo -- which is also count 1. A default of "third_party" would ask everyone, which is
    # how the literal reading of the exit criterion passes while making the product worse.
    provenance: str = "unknown"


@dataclass
class PerceptionBlock:
    garments: list[PerceptionGarment] = field(default_factory=list)
    palette: list[str] = field(default_factory=list)
    framing: Framing = field(default_factory=lambda: Framing(read_confidence="low"))
    subjects: Subjects = field(default_factory=Subjects)


# ---------------------------------------------------------------------------
# §5 PHASE B — VERDICT (taste-blind). Emits its ACTUAL JUDGMENTS. No disposition (derived).
# ---------------------------------------------------------------------------
@dataclass
class MechanicNote:
    assessment: str
    status: MechanicStatus
    # evidence retired from B's emit contract (board #468 latency: it was a per-mechanic justification
    # string NOTHING downstream read — C/narrator/disposition all ignore mechanics — so it was pure
    # output-token cost on the long-pole call. assessment stays FULL-LENGTH (#346/#348 holds). Kept
    # here (defaulted) so persisted pre-#468 artifacts still parse.
    evidence: str = ""


@dataclass
class Mechanics:
    proportion: MechanicNote
    color: MechanicNote
    fit: MechanicNote
    layering: MechanicNote


@dataclass
class OccasionFloor:
    """§8. occasion KNOWN -> {resolved, for_occasion, conditional=None}; UNKNOWN -> {resolved=None,
    for_occasion=None, conditional={<bucket>: pass|fail, ...}} one entry per FLOOR_BUCKET."""

    resolved: FloorResolved | None = None
    for_occasion: str | None = None
    conditional: dict[str, str] | None = None


@dataclass
class Break:
    id: str
    mechanic: Mechanic
    what: str  # taste-neutral, falsifiable statement of what undercuts it
    severity: Severity


@dataclass
class VerdictInner:
    # execution_score DELETED (board R3): a ~1-bit noisy scalar that R1 already removed from the
    # disposition. The verdict speaks through breaks + occasion_floor; judgment is the prose read.
    judgment: str


@dataclass
class ForcedChange:
    mechanic: str
    from_: str
    to: str
    note: str

    def to_dict(self) -> dict[str, Any]:
        # 'from' is a python keyword; store it as the schema field name.
        return {"mechanic": self.mechanic, "from": self.from_, "to": self.to, "note": self.note}


@dataclass
class CounterfactualDelta:
    vs_artifact_id: str
    forced_changes: list[ForcedChange] = field(default_factory=list)


@dataclass
class KnowledgeFired:
    slug: str
    score: float
    phase_scope: PhaseScope


@dataclass
class VerdictBlock:
    direction_read: str
    aesthetic: list[str]  # controlled vocab (config.AESTHETIC_VOCAB). Label: taste_directions.
    intent: str
    whats_carrying_it: str
    mechanics: Mechanics
    occasion_read: str
    occasion_floor: OccasionFloor
    verdict: VerdictInner
    aesthetic_note: str | None = None
    breaks: list[Break] = field(default_factory=list)  # [] is a FIRST-CLASS output
    # Cluster R commit A (#377 §3): the MECHANICAL why — one clause naming the PHYSICAL mechanism
    # behind this read. Taste-blind, like everything else B emits. Three coaching prompt sites
    # currently tell the model to INVENT this ("generate your own reason from the actual pieces");
    # emitting it first is what makes commit B's strip incapable of producing a confabulated reason.
    mechanical_why: str = ""
    counterfactual_delta: CounterfactualDelta | None = None
    knowledge_fired: list[KnowledgeFired] = field(default_factory=list)  # mechanics-scoped
    knowledge_considered: int = 0
    min_score_applied: float = 0.0


# ---------------------------------------------------------------------------
# §6 PHASE C — FIT (taste-bearing, SERIAL). Sees B's breaks. C RANKS.
# ---------------------------------------------------------------------------
@dataclass
class DirectionAlignment:
    aligned: Aligned  # vs the user's taste_identity. off_lane is RECOGNITION ONLY (board #394 §5):
    # it NEVER lowers the disposition, never adds a break, never escalates severity — only the
    # occasion floor rejects. Enforced executably by the C-invariance control (c_invariance.py).
    # note retired from C's emit contract (board #468 latency): unvoiced prose, defaulted so
    # persisted pre-#468 artifacts still parse. `aligned` (the load-bearing label) is unchanged.
    note: str = ""


@dataclass
class FixClosetItem:
    item_id: str
    confidence: float
    phrasing_tier: PhrasingTier


@dataclass
class Fix:
    rank: int
    addresses_break_id: str  # 1:1 tie to a B break -> targeted
    fix: str
    taste_direction: str  # the USER lane this fix serves (taste-bearing; C-only)
    source: FixSource
    closet_item: FixClosetItem | None = None
    consequence: str | None = None
    # T2 — which rung of the remedy ladder this fix sits on: 1 styling move, 2 layer, 3 swap,
    # 4 tailoring or purchase. Optional so a pre-T2 artifact still maps, and persisted rather than
    # discarded so the scoreboard can read the stage's OWN classification instead of inferring one
    # from the fix text with a regex that has already been wrong twice this run.
    rung: int | None = None


@dataclass
class FollowUpHint:
    kind: Literal["ownership", "occasion"]
    prompt_intent: str
    on_owned: str = "substitution"
    on_looking: str = "shop_for_item"


@dataclass
class FitBlock:
    direction_alignment: DirectionAlignment
    fixes: list[Fix] = field(default_factory=list)  # RANKED. Empty when nothing broken.
    enhancement: str | None = None  # fires ONLY when breaks == []
    recognition: str | None = None
    follow_up: FollowUpHint | None = None
    # Cluster R commit A (#377 §3): the TASTE why — one clause, why the recommended direction suits
    # THIS person over the alternative. What disagreement_register and _OPINION_HOLD_22 invent today.
    taste_why: str = ""
    # ...and the branch decision (#377 §2). `agree` is the one that matters: a two-branch rule
    # teaches her to always have an objection, which is the nitpicking failure the doctrine warns
    # about. Forced to "direct" at the join when B's floor fails — branch 1 is B's, not C's.
    #
    # ENDPOINT CAVEAT: only meaningful on `outfit_photo`. The `taste_fit` endpoint has NO verdict
    # block and its prompt does not ask for either field, so both stay at their defaults there —
    # register reads "agree" for every taste_fit artifact regardless of what she thinks. Cluster R is
    # scoped to outfit coaching (#377), so that is out of scope rather than a bug; a consumer must
    # gate on `artifact.endpoint` and not read a constant as a judgement.
    register: Register = "agree"
    knowledge_fired: list[KnowledgeFired] = field(default_factory=list)  # taste + brand scoped
    knowledge_considered: int = 0
    min_score_applied: float = 0.0


# ---------------------------------------------------------------------------
# §5b DERIVED (computed at the join, NOT by any LLM phase)
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# §5c SITUATION (board #435 §5) — a SEPARATE signal BELOW B, not a break inside it. B judges the
# garments as garments (its verdict can be CLEAN even when the occasion is wrong); the situation layer
# reads the SAME garments against occasion/weather/setting and returns its own occasion-fit. C
# synthesizes both, so "great outfit, wrong occasion" is almost-with-a-bridge, not a garment break.
# ---------------------------------------------------------------------------
@dataclass
class SituationBlock:
    occasion_fit: OccasionFit
    what_clashes: str  # what specifically reads off for the occasion ("" when on)
    bridge: str  # the one move that fixes the occasion fit ("" when on / not bridgeable)
    # Conditional read + clarification signal (board #467b). When the stated occasion is AMBIGUOUS
    # across formality levels ("a night out" = beach bar OR upscale lounge) and the outfit is right
    # for some readings but not others, occasion_fit is "conditional" and these fire so coaching can
    # ASK instead of guessing the strict reading (the defer-and-ask + partial re-run is board #467c).
    needs_clarification: bool = False
    # V6 — WEATHER AS A NAMED FIELD, not prose buried in what_clashes. Before this the only weather
    # signal in the artifact was cap_weather_veto silently moving occasion_fit from "off" to
    # "borderline", and its own docstring said so: "This adds no structured weather signal: nothing
    # in the artifact says 'this off is about temperature'." So nothing downstream could rank it,
    # and precipitation reached the spoken line in 0 of 40 audit cells including a 41F funeral in
    # the rain. Marcus's order is weather first, occasion second, garment third — and a thing that
    # goes first has to be a field you can read.
    thermal: str = "adequate"  # adequate | underdressed | overdressed
    precipitation: str = "none"  # none | needs_cover
    hinges_on: str = ""  # the unresolved variable the fit depends on, e.g. "venue formality"
    clarifying_question: str = ""  # the question to ask, e.g. "where are you headed tonight?"
    # (e) board #476 item 4 — THE LAYER SHOWS ITS WORK. The setting facts it actually took from the
    # conversation ("" when it used none). The situation read FEEDS derive_disposition, so anything
    # it reads from conversation can move the verdict; naming what it used makes a preference in the
    # room a VISIBLE per-row breach instead of a silent one (the diet_audit move, one layer over).
    context_used: str = ""


@dataclass
class DerivedBlock:
    disposition: Disposition  # label: verdict


# ---------------------------------------------------------------------------
# §2 DIET AUDIT (the enforcement, persisted on every row)
# ---------------------------------------------------------------------------
@dataclass
class DietAudit:
    perception_inputs: list[str] = field(default_factory=list)
    verdict_inputs: list[str] = field(default_factory=list)  # MUST NOT contain "taste_identity"
    fit_inputs: list[str] = field(default_factory=list)
    taste_in_verdict_room: bool = False  # invariant: always false


# ---------------------------------------------------------------------------
# §1 RUN PROVENANCE (REDLINE 3) — the cost graph for free
# ---------------------------------------------------------------------------
@dataclass
class PhaseRun:
    phase: PhaseName
    model: str
    prompt_version: str
    latency_ms: int
    tokens_in: int
    tokens_out: int
    # Board #571 merge 1: two phases can now share one physical call. The phase names stay (every
    # consumer, every persisted row and all five inspect tools key on them), so the cost of the
    # merged call is recorded ONCE — on the phase that owns it — and the passenger carries 0ms with
    # this field naming where its time actually went. Splitting the latency across both would be
    # inventing a measurement that was never taken; leaving a bare 0 would read as "free", which is
    # the same lie in the other direction. Defaulted, so every existing construction still works.
    merged_into: str | None = None
    # HOW MUCH OF tokens_out WAS THINKING RATHER THAN EMITTING (board #621).
    #
    # tokens_out is the provider's completion count, and on a reasoning model that is NOT all
    # emitted text. Measured on THE READ over five photos: gpt-5.6-terra spends a MEDIAN 21% of its
    # completion on reasoning tokens, and 46% on one of them. Nothing recorded that, so the standing
    # claim "THE READ is generation-bound at ~1000 tokens" was true and only half legible — and the
    # invisible half is exactly the half no emit-contract change can reach, which is the finding the
    # #610 output-trimming investigation turned on.
    #
    # 0 is honest on every non-reasoning path (Anthropic here has no extended thinking enabled), and
    # defaulted so every existing construction, harness and persisted row still works unchanged.
    reasoning_tokens: int = 0


# ---------------------------------------------------------------------------
# §1 TOP-LEVEL ARTIFACT
# ---------------------------------------------------------------------------
@dataclass
class VerdictArtifact:
    artifact_id: str
    session_id: str
    turn_index: int
    created_ts: str  # iso8601
    endpoint: Endpoint
    subject: SubjectBlock
    diet_audit: DietAudit
    derived: DerivedBlock
    # 1.1 — the adopted -> read_narrated rename (migration 059). Renaming a PERSISTED field is
    # exactly what this column exists to mark: the four pre-existing rows stay stamped 1.0 and keep
    # their `adopted` key, and #618 ruled to LEAVE them rather than rewrite their JSONB. With the
    # stamp the difference is legible; without it a reader hitting two key names under one version
    # has no way to tell which era a row is from — the same class of problem as a prompt_version
    # that lies.
    schema_version: str = "1.1"
    # WHO and WHICH PHOTO (board #584/#586). Both default None so every existing construction —
    # the offline harnesses, the negative control, taste_fit — is unchanged.
    #
    # user_id: the fit_block is the only per-user thing the pipeline produces, so a row without it
    #   records the answer and discards the question. It is also the key the account-deletion
    #   cascade purges on (migration 057), which is the condition the retention ruling rests on.
    # frame_hash: which photo, WITHOUT the photo. Marcus ruled frame hash and no URL — full frames
    #   are discarded and only crops persist, which is shipped and advertised, so a URL to a
    #   full-body photo beside a judgement of how someone looks is a different product.
    user_id: str | None = None
    frame_hash: str | None = None
    canonical: bool = True
    parent_artifact_id: str | None = None
    # WAS THIS READ SPOKEN TO THE USER AS THE RATING? (board #616/#618, migration 059.)
    #
    # THE DEFINITION IS LOCKED AND IT IS NARROW:
    #   True  = this verdict was voiced to the user as the rating.
    #   False = a turn TRIED to voice it and it did not land (the narration failed, the photo was
    #           superseded, or the fork declined it).
    #   None  = nobody ever asked. No compatible turn came.
    #
    # THREE STATES, THREE DIFFERENT FACTS, and #618 ruled they must not be collapsed. "Nobody asked"
    # is the common case; folding it into False would make the True/False ratio a statement about a
    # biased subset — only the turns that tried — which is the same flattery #588 refused when it
    # insisted reads that LOST the frame race still get written.
    #
    # THE FOLLOW-UP PATH DOES NOT COUNT. render_followup_context renders a held read into later
    # turns without narrating a verdict; that is USE, not narration. This column is a fact about one
    # turn, not a usage counter, and widening it would quietly turn it into one.
    #
    # It was called `adopted` until #616 — a name that reads as "the user adopted a suggestion",
    # which is a different question nobody was answering.
    read_narrated: bool | None = None
    perception: PerceptionBlock | None = None
    verdict_block: VerdictBlock | None = None
    situation_block: SituationBlock | None = None  # §5c — occasion-fit, separate from the garment verdict
    fit_block: FitBlock | None = None
    phase_runs: list[PhaseRun] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return artifact_to_dict(self)


def _asdict_factory(items: list[tuple[str, Any]]) -> dict[str, Any]:
    """dataclasses.asdict dict factory: rename ForcedChange.from_ -> 'from' for the schema."""
    out: dict[str, Any] = {}
    for k, v in items:
        out["from" if k == "from_" else k] = v
    return out


def artifact_to_dict(artifact: VerdictArtifact) -> dict[str, Any]:
    """Serialize to the frozen JSON shape (JSONB / json.dumps ready)."""
    return dataclasses.asdict(artifact, dict_factory=_asdict_factory)
