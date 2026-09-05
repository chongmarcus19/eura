"""Compile a taste sentence into a structured contract, instead of substring-scanning it.

THE FAILURE THIS REPLACES. `brand_gate._parse_taste` is a pure substring scan over a hardcoded
alias table. Measured over the 2026-09-04 sweep, TEN of sixteen personas' sentences resolved to
no graph lane at all, and the six that resolved are the six whose wording happened to match the
graph's own tags. The alias table's own comments are a running log of the same failure being
patched one phrase at a time.

But vocabulary is only half of it, and the smaller half. THE MODIFIER IS WHAT DIES:

    stated                          delivered
    British heritage                American workwear
    Italian tailoring               refined American menswear
    technical / urban techwear      outdoor hiking
    skate / thrift                  premium casual
    architectural black             anything asymmetric
    Parisian quiet                  generic feminine minimalism
    investment-grade                accessible refined casual

arthur resolves at on-lane share 1.0000 and receives Stan Ray painter pants and $12.74 Dickies
tees — American workwear against a British-countryside brief, with two Barbour scarves and one
Filson jacket the only lineage-correct cards across twelve drops. So "81% on-lane means the
mechanism is sound" is retired: `graph_brand_share` validates LABEL AGREEMENT, not stylistic
fidelity, and a lane tag alone cannot carry "British".

WHAT THIS DOES NOT DO. It does not edit the brand graph. Nine of the ten lane-resolution
failures already have the correct brands sitting in the pool — elena/The Frankie Shop,
luca/Todd Snyder and A.P.C., richard/Buck Mason and Sunspel, sofia/A.P.C. and Alex Mill,
omar/Cotopaxi. Those are routing failures. Only hana is genuine coverage
(`graph_brand_share` 0.0000 across all three of her control drops), and she is on the curation
gap list rather than in this module.

AND IT NEVER SILENTLY SUBSTITUTES. Today hana, elena and nina fall through to an emergent
heritage-Americana default — `mart_factory` orders an all-zero look pool by tier and then by
AUTHORED FILE POSITION, and position one is `rugged_casual_fall` — and the result looks
plausible, which is why it survived a full run and two reviews. An unresolved intent here is
reported as unresolved. See `IntentContract.resolved`.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

# CLOSED ENUMS, and the closure is the point. Finding B of the Gate 0 forensics: the existing
# extractor is non-deterministic across identical doses — luca's one sentence, repeated three
# times, fragmented into 'soft Italian tailoring':1, 'Italian tailoring':2, 'unstructured':1,
# so no key ever reached three doses and the ledger never got the dose the design assumed.
# Free text cannot be an allowed output of this stage or that recurs.
SILHOUETTES = ("slim", "relaxed", "oversized", "structured", "unstructured", "cropped", "distressed")
CHANNEL_CONDITIONS = ("new", "curated_resale", "vintage")
REGISTERS = ("budget", "accessible", "premium", "luxury")

# The graph's own vocabulary. A lane the compiler emits must land in here or it is not a lane —
# it is a word, and the whole failure being fixed is words that look like lanes.
_GRAPH_TAGS: frozenset[str] = frozenset(
    {
        "athletic",
        "avant-garde",
        "business-casual",
        "casual-default",
        "classic",
        "coastal",
        "contemporary",
        "creative",
        "fashion-forward",
        "gorpcore",
        "heritage",
        "japanese-workwear",
        "minimalist",
        "outdoor",
        "prep",
        "print-led",
        "romantic",
        "scandi",
        "staples",
        "streetwear",
        "tailored",
        "workwear",
    }
)


@dataclass
class IntentContract:
    """What the user actually asked for, in fields the downstream stages can each enforce.

    THE SPLIT IS THE DESIGN. `lanes` is the only field the brand graph can express, and it is
    the only one that has ever been enforced. Everything beside it — lineage, silhouette,
    material, register, condition — is precisely what the graph cannot hold, which is why
    arthur's "British" evaporated while his "heritage" survived. Those fields are enforced at
    ITEM level downstream (Gate 4), not here.
    """

    lineage: str = ""  # regional / cultural origin — the field that dies today
    silhouette: tuple[str, ...] = ()  # closed enum
    material: tuple[str, ...] = ()  # tweed, waxed cotton, technical shell, linen
    palette: tuple[str, ...] = ()
    register: str = ""  # quality tier intent, SEPARATE from budget
    price_ceiling: float | None = None
    channel_condition: str = ""  # closed enum
    hard_avoids: tuple[str, ...] = ()  # silhouette and condition terms, item-level
    lanes: tuple[str, ...] = ()  # mapped into graph vocabulary, validated
    unresolved: tuple[str, ...] = ()  # what could not be mapped — REPORTED, never defaulted
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def resolved(self) -> bool:
        """A contract is resolved when it carries a lane the graph can act on.

        Deliberately NOT "the LLM returned something". It returns something for every input;
        the question is whether any of it reaches the graph, and that is the question the old
        path answered wrong for ten of sixteen personas while looking fine.
        """
        return bool(self.lanes)

    @property
    def usable(self) -> bool:
        """Enough to steer sourcing at all — a lane, or an item-level constraint that the
        Gate 4 filters can enforce even with no lane."""
        return bool(self.lanes or self.material or self.silhouette or self.hard_avoids)


_PROMPT = """You convert a person's description of their style into a structured contract.

Return ONLY a JSON object with these keys:
  lineage            string. The regional or cultural origin of the aesthetic, if one is
                     stated or clearly implied. "British countryside", "Italian tailoring",
                     "Japanese avant-garde", "Parisian". "" if none.
  lanes              array of strings, ONLY from this list: {tags}
                     Choose every one that genuinely applies. [] if none apply.
  silhouette         array of strings, ONLY from: {silhouettes}. [] if unstated.
  material           array of specific fabrications named or clearly implied: "tweed",
                     "waxed cotton", "technical shell", "linen". [] if unstated.
  palette            array of colour words. [] if unstated.
  register           one of: {registers}, or "". The QUALITY tier intended, which is not the
                     same as a budget: "investment pieces" is premium even with no price named.
  price_ceiling      number, or null. Only when an actual figure is stated.
  channel_condition  one of: {conditions}, or "". "vintage" for secondhand/thrifted intent,
                     "curated_resale" for authenticated resale, "new" only if stated.
  hard_avoids        array of things to exclude. Fit, silhouette and condition words belong
                     here: "slim", "oversized", "distressed", "pristine".

RULES
- Never invent a lineage, material or lane that is not supported by the text.
- "keep it X" means KEEP X. X is a preference, never an avoid.
- Prefer [] over a guess. An empty field is reported honestly downstream; a wrong one is not.

Text: {text}"""


def build_prompt(text: str) -> str:
    return _PROMPT.format(
        tags=", ".join(sorted(_GRAPH_TAGS)),
        silhouettes=", ".join(SILHOUETTES),
        registers=", ".join(REGISTERS),
        conditions=", ".join(CHANNEL_CONDITIONS),
        text=text,
    )


def _as_tuple(
    v: Any, allowed: tuple[str, ...] | frozenset[str] | None = None
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """(kept, rejected). Anything outside `allowed` is REJECTED and reported, never coerced —
    a value silently snapped to the nearest enum is how "architectural black" became "anything
    asymmetric"."""
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, list):
        return (), ()
    kept, bad = [], []
    for item in v:
        t = str(item).strip().lower().replace(" ", "_") if allowed else str(item).strip()
        if not t:
            continue
        if allowed is None or t in allowed:
            kept.append(t)
        else:
            bad.append(str(item).strip())
    return tuple(dict.fromkeys(kept)), tuple(dict.fromkeys(bad))


def _as_enum(v: Any, allowed: tuple[str, ...]) -> tuple[str, str]:
    """(kept, rejected) for a single-valued closed enum."""
    t = str(v or "").strip().lower().replace(" ", "_")
    if not t:
        return "", ""
    return (t, "") if t in allowed else ("", str(v).strip())


def parse_contract(obj: Any) -> IntentContract:
    """Validate a model response into a contract. Pure — no I/O, so it is fully testable."""
    if not isinstance(obj, dict):
        return IntentContract(unresolved=("unparsable_response",), raw={"unparsed": str(obj)[:200]})

    lanes, bad_lanes = _as_tuple(obj.get("lanes"), _GRAPH_TAGS)
    silhouette, bad_sil = _as_tuple(obj.get("silhouette"), SILHOUETTES)
    condition, bad_cond = _as_enum(obj.get("channel_condition"), CHANNEL_CONDITIONS)
    register, bad_reg = _as_enum(obj.get("register"), REGISTERS)
    material, _ = _as_tuple(obj.get("material"))
    palette, _ = _as_tuple(obj.get("palette"))
    avoids, _ = _as_tuple(obj.get("hard_avoids"))

    ceiling = obj.get("price_ceiling")
    try:
        ceiling = float(ceiling) if ceiling is not None else None
    except (TypeError, ValueError):
        ceiling = None

    unresolved = tuple(
        dict.fromkeys([*bad_lanes, *bad_sil, *([bad_cond] if bad_cond else []), *([bad_reg] if bad_reg else [])])
    )
    return IntentContract(
        lineage=str(obj.get("lineage") or "").strip(),
        silhouette=silhouette,
        material=material,
        palette=palette,
        register=register,
        price_ceiling=ceiling,
        channel_condition=condition,
        hard_avoids=avoids,
        lanes=lanes,
        unresolved=unresolved,
        raw=obj,
    )


async def compile_intent(text: str, *, completer: Any = None) -> IntentContract:
    """One gpt-4o-mini call between the user's language and the graph lookup.

    A failure returns an EMPTY contract carrying the reason, never a default lane. That is the
    whole behavioural difference from the path it replaces: the old one fell through to an
    emergent heritage-Americana default and produced a plausible feed, which is strictly worse
    than an honestly thin one because nobody can see it happen.
    """
    if not (text or "").strip():
        return IntentContract(unresolved=("empty_input",))
    fn = completer
    if fn is None:
        from services.llm.task_completer import complete

        async def fn(prompt: str) -> str:
            return await complete("intent_classification", prompt)

    try:
        raw = await fn(build_prompt(text))
        obj = json.loads(raw[raw.index("{") : raw.rindex("}") + 1]) if "{" in raw else None
    except Exception as e:
        logger.warning("intent_compiler: parse failed (%s) — reporting unresolved, NOT defaulting", e)
        return IntentContract(unresolved=("compile_failed",), raw={"error": str(e)})

    contract = parse_contract(obj)
    if not contract.resolved:
        # LOUD, because this is the exact condition that used to be invisible. hana, elena and
        # nina fell through here on every drop of the 2026-09-04 run and the report never said so.
        logger.warning(
            "intent_compiler: NO LANE resolved for %r (unresolved=%s) — the caller must ship "
            "short or widen explicitly; it must not substitute a default lane",
            text[:80],
            contract.unresolved,
        )
    return contract
